from fractions import Fraction
from typing import Any, Dict, Iterator, List, Union
from unittest.mock import Mock

import networkx as nx
import pytest
from digraphx.tiny_digraph import TinyDiGraph

from nnsplace.placement import NnsPlacer, create_flow_graph
from nnsplace.placement_cfg import NnsConfig


# Mock Netlist class for testing
class MockNetlist:
    def __init__(
        self,
        modules: Union[range, List[Any]],
        num_modules: int,
        num_pads: int,
        ugraph: nx.Graph,
        nets: Union[range, List[Any]],
        module_weight: Dict[Any, int],
    ):
        self.modules = modules
        self.num_modules = num_modules
        self.num_pads = num_pads
        self.ugraph = ugraph
        self.nets = nets
        self.module_weight = module_weight

    def number_of_modules(self) -> int:
        return self.num_modules

    def __iter__(self) -> Iterator:
        return iter(self.modules)


def test_create_flow_graph_tiny_digraph() -> None:
    # Test case where modules is a range, should return TinyDiGraph
    modules = range(5)
    num_modules = 5
    num_pads = 1
    gr_mock = {"net1": [0, 1, 2], "net2": [2, 3, 4]}
    nets = ["net1", "net2"]
    module_weight = {0: 1, 1: 1, 2: 1, 3: 1, 4: 0}  # 4 is a pad

    netlist = MockNetlist(modules, num_modules, num_pads, gr_mock, nets, module_weight)
    flow_graph = create_flow_graph(netlist)  # type: ignore[arg-type]

    assert isinstance(flow_graph, TinyDiGraph)
    assert flow_graph.graph["num_modules"] == num_modules
    assert flow_graph.graph["num_pads"] == num_pads
    assert (0, 1) in flow_graph.edges()
    assert (1, 0) in flow_graph.edges()
    assert (2, 3) in flow_graph.edges()
    assert (3, 2) in flow_graph.edges()
    assert (4, 3) in flow_graph.edges()


def test_create_flow_graph_networkx_digraph() -> None:
    # Test case where modules is a list, should return nx.DiGraph
    modules = ["m0", "m1", "m2", "m3", "p0"]
    num_modules = 5
    num_pads = 1
    gr_mock = {"net1": ["m0", "m1", "m2"], "net2": ["m2", "m3", "p0"]}
    nets = ["net1", "net2"]
    module_weight = {"m0": 1, "m1": 1, "m2": 1, "m3": 1, "p0": 0}  # p0 is a pad

    netlist = MockNetlist(modules, num_modules, num_pads, gr_mock, nets, module_weight)
    flow_graph = create_flow_graph(netlist)  # type: ignore[arg-type]

    assert isinstance(flow_graph, nx.DiGraph)
    assert flow_graph.graph["num_modules"] == num_modules
    assert flow_graph.graph["num_pads"] == num_pads
    assert ("m0", "m1") in flow_graph.edges()
    assert ("m1", "m0") in flow_graph.edges()
    assert ("m2", "m3") in flow_graph.edges()
    assert ("m3", "m2") in flow_graph.edges()
    assert ("p0", "m3") in flow_graph.edges()
    assert ("m3", "p0") in flow_graph.edges()


class TestNnsPlacer:
    @pytest.fixture
    def mock_netlist(self) -> Any:
        modules = range(5)
        num_modules = 5
        num_pads = 1
        gr_mock = {"net1": [0, 1, 2], "net2": [2, 3, 4]}
        nets = ["net1", "net2"]
        module_weight = {0: 1, 1: 1, 2: 1, 3: 1, 4: 0}
        return MockNetlist(modules, num_modules, num_pads, gr_mock, nets, module_weight)

    @pytest.fixture
    def mock_nnsconfig(self) -> Any:
        cfg = Mock()
        cfg.grid = [30, 10]  # x_grid, y_grid
        cfg.delta = [1, 2]  # x_cost_factor, y_cost_factor
        return cfg

    def test_nnsplacer_init(self, mock_netlist: Any, mock_nnsconfig: Any) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        assert placer.hyprgraph == mock_netlist
        assert placer.cfg == mock_nnsconfig
        assert placer.count == [
            [0 for _ in range(mock_nnsconfig.grid[0] + 2)],
            [0 for _ in range(mock_nnsconfig.grid[1] + 2)],
        ]
        assert placer.limit == [10, 29]
        assert isinstance(placer.ugraph, TinyDiGraph)

    def test_compact_flow_costs(self, mock_netlist: Any) -> None:
        """A solve only needs one cost record per distinct separation."""
        placer = NnsPlacer(mock_netlist, NnsConfig(10, 10, 3, 7))
        place = [{i: i + 1 for i in range(5)}, {i: 1 for i in range(5)}]
        placer.count[0][1:6] = [1] * 5
        placer.count[1][1] = 5
        _, cycle = placer.apply_howard(place, 1)
        arcs = [arc for row in placer._adj.values() for arc in row.values()]
        assert {arc["cost"] for arc in arcs} == {0, 3, 6}
        assert len({id(arc) for arc in arcs}) == 3

        # Returned cycle records must not leak shared mutable state.
        assert cycle == [{"cost": 6}, {"cost": 6}]
        cycle[0]["cost"] = -1
        assert cycle[1]["cost"] == 6
        assert all(arc["cost"] >= 0 for arc in arcs)

        # Reading the public graph must give every arc independent attributes.
        graph = placer.ugraph
        assert isinstance(graph, TinyDiGraph)
        assert graph[0][1] == {"cost": 3}
        graph[0][1]["label"] = "forward"
        assert graph[1][0] == {"cost": 3}
        placer.apply_howard(place, 0)
        assert placer.ugraph is graph
        expected = 7 * abs(place[1][0] - place[1][1])
        assert graph[0][1] == {"cost": expected, "label": "forward"}
        assert graph[1][0] == {"cost": expected}

    def test_flow_order_and_public_edits(self) -> None:
        """Keep the driver order, duplicate suppression and isolated modules."""
        modules = ["driver", "b", "a", "isolated"]
        nets = {"n0": ["a", "driver", "b"], "n1": ["b", "driver"]}
        netlist = MockNetlist(
            modules, 4, 0, nets, list(nets), dict.fromkeys(modules, 1)
        )
        netlist.net_driver = {"n0": "driver", "n1": "driver"}
        placer = NnsPlacer(netlist, NnsConfig(10, 10))
        place = [dict(zip(modules, [2, 3, 1, 9])), dict.fromkeys(modules, 1)]
        assert placer.calc_worst_wirelength(place) == 1
        assert placer.calc_worst_wirelength_v("isolated", place) == 0

        graph = placer.ugraph
        assert isinstance(graph, nx.DiGraph)
        assert list(graph) == modules
        assert list(graph.neighbors("driver")) == ["a", "b"]
        assert list(graph.predecessors("driver")) == ["a", "b"]
        assert not graph.has_edge("a", "b")
        assert graph["driver"]["a"] == {}
        graph.add_edge("a", "isolated")
        assert placer.calc_worst_wirelength_v("a", place) == 8

    def test_cost(self, mock_netlist: Any, mock_nnsconfig: Any) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        assert placer.cost(5, 0) == 5 * mock_nnsconfig.delta[0]
        assert placer.cost(10, 1) == 10 * mock_nnsconfig.delta[1]

    def test_cost_inv(self, mock_netlist: Any, mock_nnsconfig: Any) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        assert placer.cost_inv(5, 0) == Fraction(5, mock_nnsconfig.delta[0])
        assert placer.cost_inv(10, 1) == Fraction(10, mock_nnsconfig.delta[1])

    def test_calc_worst_wirelength(
        self, mock_netlist: Any, mock_nnsconfig: Any
    ) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        place: list[dict[Any, int]] = [
            {0: 0, 1: 1, 2: 2, 3: 3, 4: 4},
            {0: 0, 1: 1, 2: 2, 3: 3, 4: 4},
        ]  # x_coords, y_coords
        # Edges in flow_graph: (0,1), (1,0), (0,2), (2,0), (1,2), (2,1), (2,3), (3,2), (2,4), (4,2), (3,4), (4,3)
        # Let's check (0,2): x_diff = 2, y_diff = 2. cost = 2*1 + 2*2 = 6
        # Let's check (2,3): x_diff = 1, y_diff = 1. cost = 1*1 + 1*2 = 3
        # Let's check (2,4): x_diff = 2, y_diff = 2. cost = 2*1 + 2*2 = 6
        # Let's check (3,4): x_diff = 1, y_diff = 1. cost = 1*1 + 1*2 = 3
        # Worst wirelength should be 6
        assert placer.calc_worst_wirelength(place) == 6

    def test_calc_worst_wirelength_v(
        self, mock_netlist: Any, mock_nnsconfig: Any
    ) -> None:
        NnsPlacer(mock_netlist, mock_nnsconfig)
        # For v=0, neighbors are 1, 2
        # (0,1): x_diff = 1, y_diff = 1. cost = 1*1 + 1*2 = 3
        # (0,2): x_diff = 2, y_diff = 2. cost = 2*1 + 2*2 = 6
        # Worst for v=0 should be 6

    # def test_init_placement(self, mock_netlist, mock_nnsconfig, mocker) -> None:
    #     placer = NnsPlacer(mock_netlist, mock_nnsconfig)
    #     place = [[0] * mock_netlist.num_modules, [0] * mock_netlist.num_modules]

    #     # Mock shuffle to make placement deterministic
    #     mocker.patch(
    #         "nnsplace.placement.shuffle", side_effect=lambda x: None
    #     )  # No actual shuffling

    #     placer.init_placement(place)

    #     # Assuming modules are 0, 1, 2, 3, 4 and grid is 10x10
    #     # The placement should be sequential if shuffle does nothing
    #     # col 27 is skipped
    #     expected_place_x = [1, 2, 3, 4, 5]
    #     expected_place_y = [1, 1, 1, 1, 1]

    #     assert place[0] == expected_place_x
    #     assert place[1] == expected_place_y
    #     assert placer.count[0][1] == 1  # module 0 at col 1
    #     assert placer.count[0][2] == 1  # module 1 at col 2
    #     assert placer.count[0][3] == 1  # module 2 at col 3
    #     assert placer.count[0][4] == 1  # module 3 at col 4
    #     assert placer.count[0][5] == 1  # module 4 at col 5
    #     assert placer.count[1][1] == 5  # all modules at row 1

    def test_calc_total_hull_length(
        self, mock_netlist: Any, mock_nnsconfig: Any
    ) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        # dist represents coordinates along one axis
        dist: dict[Any, int] = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}  # module 0 to 4
        # net1: [0, 1, 2]. hull: [0, 2]. length = 2. cost = 2 * delta[0] = 2 * 1 = 2
        # net2: [2, 3, 4]. hull: [2, 4]. length = 2. cost = 2 * delta[0] = 2 * 1 = 2
        # Total = 2 + 2 = 4
        assert placer.calc_total_hull_length(dist, 0) == 4

    def test_calc_total_HPWL(self, mock_netlist: Any, mock_nnsconfig: Any) -> None:
        placer = NnsPlacer(mock_netlist, mock_nnsconfig)
        place: list[dict[Any, int]] = [
            {0: 0, 1: 1, 2: 2, 3: 3, 4: 4},
            {0: 0, 1: 1, 2: 2, 3: 3, 4: 4},
        ]  # x_coords, y_coords
        # x-axis: net1 hull length = 2, net2 hull length = 2. total_x = 2*1 + 2*1 = 4
        # y-axis: net1 hull length = 2, net2 hull length = 2. total_y = 2*2 + 2*2 = 8
        # Total HPWL = 4 + 8 = 12
        assert placer.calc_total_HPWL(place) == 12

    def test_line_cap_ratio_caps_limit(self, mock_netlist: Any) -> None:
        """line_cap_ratio must cap the per-line limit from sqrt(num_cells)."""
        # num_cells = 5 - 1 = 4 -> ceil(sqrt(4) * 1.2) = ceil(2.4) = 3
        cfg = NnsConfig(100, 100, 40, 40, line_cap_ratio=1.2)
        placer = NnsPlacer(mock_netlist, cfg)  # type: ignore[arg-type]
        assert placer.grid_limit == [100, 99]
        assert placer.limit == [3, 3]
        # io ring keeps its own pad-based capacity, not the sqrt-capped core limit
        assert placer.io_limit == [1, 1]  # ceil(num_pads / 2) = ceil(1 / 2)

    def test_io_limit_half_pads(self, mock_netlist: Any) -> None:
        """I/O ring cap = ceil(num_pads/2), so two opposite edges always suffice."""
        cfg = NnsConfig(100, 100, 40, 40)
        placer = NnsPlacer(mock_netlist, cfg)  # type: ignore[arg-type]
        assert placer.grid_limit == [100, 99]
        assert placer.limit == [100, 99]  # no ratio -> grid capacity
        assert placer.io_limit == [1, 1]
