"""Unit tests for the transit graph, PyTorch ST-GNN model, and NMEA hardware parser."""

from __future__ import annotations

import torch

from config import EDGE_FEATURE_DIM, NODE_FEATURE_DIM, SEQUENCE_LEN
from data.transit_network import STOP_IDS, build_normalized_adjacency, match_gps_to_route
from hardware.serial_gps_bridge import nmea_coord_to_decimal, parse_nmea_sentence
from ml.model import SpatioTemporalETAModel
from ml.predictor import ETAPredictor


def test_normalized_adjacency_symmetry_and_shape() -> None:
    adj = torch.tensor(build_normalized_adjacency(), dtype=torch.float32)
    n = len(STOP_IDS)
    assert adj.shape == (n, n)
    assert torch.allclose(adj, adj.T, atol=1e-5)
    assert torch.all(torch.diag(adj) > 0)


def test_st_gnn_forward_pass_positive() -> None:
    n = len(STOP_IDS)
    model = SpatioTemporalETAModel(
        num_nodes=n,
        node_feat_dim=NODE_FEATURE_DIM,
        edge_feat_dim=EDGE_FEATURE_DIM,
        bus_ctx_dim=4,
    )
    adj = torch.tensor(build_normalized_adjacency(), dtype=torch.float32)
    node_seq = torch.randn(2, SEQUENCE_LEN, n, NODE_FEATURE_DIM)
    src_idx = torch.tensor([0, 3], dtype=torch.long)
    dst_idx = torch.tensor([3, 4], dtype=torch.long)
    edge_feats = torch.rand(2, EDGE_FEATURE_DIM)
    bus_ctx = torch.rand(2, 4)

    out = model(node_seq, adj, src_idx, dst_idx, edge_feats, bus_ctx)
    assert out.shape == (2,)
    assert torch.all(out > 0.3)


def test_map_matching_snaps_gps_to_route() -> None:
    # Near Clock Tower Cross (S04: 11.0225, 76.9635) on Route R101-FWD
    matched = match_gps_to_route(11.0230, 76.9640, "R101-FWD")
    assert matched["from_stop_id"] == "S04"
    assert matched["to_stop_id"] == "S05"
    assert 0.0 <= matched["segment_fraction"] <= 1.0
    assert matched["off_route_km"] < 0.5


def test_predictor_responds_to_congestion_and_speed() -> None:
    predictor = ETAPredictor(auto_train=True)
    smooth = predictor.predict_route_etas("R101-FWD", segment_index=1, segment_fraction=0.2, current_speed_kmh=28.0)
    predictor.update_traffic_state(
        stop_congestion_updates={"S04": 0.92, "S05": 0.92, "S06": 0.88},
        stop_speed_updates={"S04": 7.0, "S05": 7.0, "S06": 8.0},
        force_snapshot=True,
    )
    congested = predictor.predict_route_etas("R101-FWD", segment_index=1, segment_fraction=0.2, current_speed_kmh=8.0)
    assert congested["total_predicted_minutes"] > smooth["total_predicted_minutes"]


def test_nmea_parser_for_usb_gps_hardware() -> None:
    # 1101.3500 N -> 11 + 1.35/60 = 11.0225
    assert nmea_coord_to_decimal("1101.3500", "N") == 11.0225
    assert nmea_coord_to_decimal("07657.8100", "E") == 76.9635

    gps_state = {
        "lat": 0.0,
        "lon": 0.0,
        "speed_kmh": 0.0,
        "heading_deg": 0.0,
        "satellites": 0,
        "hdop": 99.9,
        "fix_valid": False,
    }
    gga = "$GPGGA,062204.00,1101.3500,N,07657.8100,E,1,09,1.05,410.2,M,-91.0,M,,"
    rmc = "$GPRMC,062204.00,A,1101.3500,N,07657.8100,E,14.50,52.3,171226,,,A"
    assert parse_nmea_sentence(gga, gps_state) is False
    assert parse_nmea_sentence(rmc, gps_state) is True
    assert gps_state["fix_valid"] is True
    assert gps_state["satellites"] == 9
    assert gps_state["lat"] == 11.0225
    assert gps_state["lon"] == 76.9635
    assert gps_state["speed_kmh"] > 25.0
