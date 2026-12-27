"""Moo lobby-to-lobby circuit using the shared party entry and counted worker."""
from .escape_circuit import EscapeCircuit, run as run_circuit
from .moo_map1 import MooMap1
from .moo_map2 import MooMap2
from .moo_map3 import MooMap3

SCRIPT_ID = 'party/moo/circuit'


class MooCircuit(EscapeCircuit):
    routes = (MooMap1, MooMap2, MooMap3)
    label = '姆嗚'


def run(game_exe, executor, stop, report, *, maximum=1, completed=lambda count: None):
    return run_circuit(game_exe, executor, stop, report, maximum=maximum,
                       completed=completed, loop_type=MooCircuit)
