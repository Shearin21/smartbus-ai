"""Training pipeline for the Spatio-Temporal Graph Neural Network ETA predictor."""

from __future__ import annotations

import json
import time
from typing import Dict

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

from config import (
    ARTIFACTS_DIR,
    EDGE_FEATURE_DIM,
    GNN_HIDDEN_DIM,
    GRU_HIDDEN_DIM,
    LEARNING_RATE,
    METRICS_PATH,
    MODEL_PATH,
    NODE_FEATURE_DIM,
    TRAIN_EPOCHS,
)
from data.transit_network import STOP_IDS
from ml.dataset import generate_historical_dataset
from ml.model import SpatioTemporalETAModel


def train_and_save_model(epochs: int = TRAIN_EPOCHS, verbose: bool = True) -> Dict[str, object]:
    """Train the ST-GNN model on historical transit data and persist weights & metrics."""
    torch.manual_seed(42)
    np.random.seed(42)
    start_ts = time.time()

    tensors, df = generate_historical_dataset(num_time_steps=420, seed=42, save_csv=True)
    n_samples = tensors["y"].size(0)
    perm = torch.randperm(n_samples)
    split = int(0.82 * n_samples)
    train_idx, val_idx = perm[:split], perm[split:]

    train_ds = TensorDataset(
        tensors["node_seq"][train_idx],
        tensors["src_idx"][train_idx],
        tensors["dst_idx"][train_idx],
        tensors["edge_feats"][train_idx],
        tensors["bus_ctx"][train_idx],
        tensors["y"][train_idx],
    )
    val_ds = TensorDataset(
        tensors["node_seq"][val_idx],
        tensors["src_idx"][val_idx],
        tensors["dst_idx"][val_idx],
        tensors["edge_feats"][val_idx],
        tensors["bus_ctx"][val_idx],
        tensors["y"][val_idx],
    )

    train_loader = DataLoader(train_ds, batch_size=64, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=128, shuffle=False)
    adj_norm = tensors["adj_norm"]

    model = SpatioTemporalETAModel(
        num_nodes=len(STOP_IDS),
        node_feat_dim=NODE_FEATURE_DIM,
        edge_feat_dim=EDGE_FEATURE_DIM,
        bus_ctx_dim=4,
        gnn_hidden=GNN_HIDDEN_DIM,
        gru_hidden=GRU_HIDDEN_DIM,
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)
    criterion = nn.SmoothL1Loss(beta=0.5)

    best_val_mae = float("inf")
    best_state = None
    history = []

    for epoch in range(1, epochs + 1):
        model.train()
        train_losses = []
        for node_seq, src_idx, dst_idx, edge_feats, bus_ctx, y in train_loader:
            optimizer.zero_grad()
            preds = model(node_seq, adj_norm, src_idx, dst_idx, edge_feats, bus_ctx)
            loss = criterion(preds, y)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            optimizer.step()
            train_losses.append(float(loss.item()))
        scheduler.step()

        model.eval()
        val_preds_all, val_y_all = [], []
        with torch.no_grad():
            for node_seq, src_idx, dst_idx, edge_feats, bus_ctx, y in val_loader:
                preds = model(node_seq, adj_norm, src_idx, dst_idx, edge_feats, bus_ctx)
                val_preds_all.append(preds.numpy())
                val_y_all.append(y.numpy())

        val_preds_np = np.concatenate(val_preds_all)
        val_y_np = np.concatenate(val_y_all)
        val_mae = float(np.mean(np.abs(val_preds_np - val_y_np)))
        val_rmse = float(np.sqrt(np.mean((val_preds_np - val_y_np) ** 2)))
        train_loss = float(np.mean(train_losses))

        if val_mae < best_val_mae:
            best_val_mae = val_mae
            best_state = {k: v.clone() for k, v in model.state_dict().items()}

        if epoch in {1, 10, 25, 45, epochs} or epoch == epochs:
            history.append(
                {
                    "epoch": epoch,
                    "train_loss": round(train_loss, 4),
                    "val_mae_min": round(val_mae, 4),
                    "val_rmse_min": round(val_rmse, 4),
                }
            )
            if verbose:
                print(
                    f"[Epoch {epoch:02d}/{epochs}] "
                    f"train_loss={train_loss:.4f} | val_MAE={val_mae:.3f} min | val_RMSE={val_rmse:.3f} min"
                )

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "model_state_dict": best_state or model.state_dict(),
            "num_nodes": len(STOP_IDS),
            "node_feat_dim": NODE_FEATURE_DIM,
            "edge_feat_dim": EDGE_FEATURE_DIM,
            "gnn_hidden": GNN_HIDDEN_DIM,
            "gru_hidden": GRU_HIDDEN_DIM,
        },
        MODEL_PATH,
    )

    metrics = {
        "architecture": "SpatioTemporalETAModel (2-Layer GCN + GRU + Edge MLP)",
        "num_stops_nodes": len(STOP_IDS),
        "total_samples": int(n_samples),
        "train_samples": int(len(train_idx)),
        "val_samples": int(len(val_idx)),
        "historical_csv_rows": int(len(df)),
        "epochs": epochs,
        "best_val_mae_minutes": round(best_val_mae, 4),
        "final_val_rmse_minutes": history[-1]["val_rmse_min"] if history else None,
        "training_seconds": round(time.time() - start_ts, 2),
        "history": history,
    }
    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    result = train_and_save_model()
    print("Training complete:", json.dumps(result, indent=2))
