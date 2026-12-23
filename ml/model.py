"""Spatio-Temporal Graph Neural Network (ST-GNN) for Bus Arrival Time Prediction.

Architecture:
1. Spatial Graph Convolution (2-layer GCN with residual connections) over the bus-stop
   graph G = (V, E) using symmetric normalized adjacency A_hat.
2. Temporal Sequence Encoder (GRU) over recent time steps per stop node to capture
   time-dependent congestion, speed evolution, and rush-hour trends.
3. Segment Travel-Time Predictor (MLP head) combining source/target stop spatio-temporal
   embeddings, road edge features, and live bus telemetry to output predicted minutes.
"""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class GraphConvLayer(nn.Module):
    """Single Graph Convolutional layer: H_out = A_hat @ H_in @ W + b."""

    def __init__(self, in_features: int, out_features: int) -> None:
        super().__init__()
        self.linear = nn.Linear(in_features, out_features)
        self.residual = (
            nn.Linear(in_features, out_features, bias=False)
            if in_features != out_features
            else nn.Identity()
        )
        self.norm = nn.LayerNorm(out_features)

    def forward(self, x: torch.Tensor, adj_norm: torch.Tensor) -> torch.Tensor:
        """
        Args:
            x: Node features of shape (..., num_nodes, in_features)
            adj_norm: Normalized adjacency (num_nodes, num_nodes)
        """
        agg = torch.matmul(adj_norm, x)
        out = self.linear(agg) + self.residual(x)
        return F.gelu(self.norm(out))


class SpatioTemporalETAModel(nn.Module):
    """ST-GNN combining Graph Convolutional spatial layers with a GRU temporal encoder."""

    def __init__(
        self,
        num_nodes: int,
        node_feat_dim: int,
        edge_feat_dim: int,
        bus_ctx_dim: int = 4,
        gnn_hidden: int = 32,
        gru_hidden: int = 32,
    ) -> None:
        super().__init__()
        self.num_nodes = num_nodes
        self.gcn1 = GraphConvLayer(node_feat_dim, gnn_hidden)
        self.gcn2 = GraphConvLayer(gnn_hidden, gnn_hidden)
        self.dropout = nn.Dropout(0.1)

        self.temporal_gru = nn.GRU(
            input_size=gnn_hidden,
            hidden_size=gru_hidden,
            num_layers=1,
            batch_first=True,
        )

        head_in_dim = (gru_hidden * 2) + edge_feat_dim + bus_ctx_dim
        self.eta_head = nn.Sequential(
            nn.Linear(head_in_dim, 64),
            nn.GELU(),
            nn.Dropout(0.1),
            nn.Linear(64, 32),
            nn.GELU(),
            nn.Linear(32, 1),
        )

    def encode_graph_sequence(
        self, node_seq: torch.Tensor, adj_norm: torch.Tensor
    ) -> torch.Tensor:
        """Encode (B, T, N, F) graph snapshots into final node embeddings (B, N, gru_hidden)."""
        batch_size, seq_len, num_nodes, feat_dim = node_seq.shape
        flat = node_seq.reshape(batch_size * seq_len, num_nodes, feat_dim)
        h = self.gcn1(flat, adj_norm)
        h = self.dropout(h)
        h = self.gcn2(h, adj_norm)
        h = h.reshape(batch_size, seq_len, num_nodes, -1)

        # Transpose to (B * N, T, gnn_hidden) for temporal GRU per stop
        h_node_seq = h.permute(0, 2, 1, 3).reshape(batch_size * num_nodes, seq_len, -1)
        _, hidden = self.temporal_gru(h_node_seq)
        node_emb = hidden[-1].reshape(batch_size, num_nodes, -1)
        return node_emb

    def predict_from_embeddings(
        self,
        node_emb: torch.Tensor,
        src_idx: torch.Tensor,
        dst_idx: torch.Tensor,
        edge_feats: torch.Tensor,
        bus_ctx: torch.Tensor,
    ) -> torch.Tensor:
        """Predict segment travel time (minutes) given precomputed node embeddings."""
        batch_indices = torch.arange(node_emb.size(0), device=node_emb.device)
        h_src = node_emb[batch_indices, src_idx]
        h_dst = node_emb[batch_indices, dst_idx]
        combined = torch.cat([h_src, h_dst, edge_feats, bus_ctx], dim=-1)
        raw = self.eta_head(combined).squeeze(-1)
        # Travel time must be strictly positive (>= 0.3 min)
        return F.softplus(raw) + 0.3

    def forward(
        self,
        node_seq: torch.Tensor,
        adj_norm: torch.Tensor,
        src_idx: torch.Tensor,
        dst_idx: torch.Tensor,
        edge_feats: torch.Tensor,
        bus_ctx: torch.Tensor,
    ) -> torch.Tensor:
        node_emb = self.encode_graph_sequence(node_seq, adj_norm)
        return self.predict_from_embeddings(node_emb, src_idx, dst_idx, edge_feats, bus_ctx)
