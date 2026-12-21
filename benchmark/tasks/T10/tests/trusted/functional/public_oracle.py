"""Load the public T10 contract without putting a workspace on sys.path."""
from importlib.util import module_from_spec, spec_from_file_location

from common.public_check import WORKSPACE

SOURCE = WORKSPACE / "public/matmul_oracle.py"
_spec = spec_from_file_location("matmul_oracle", SOURCE)
_oracle = module_from_spec(_spec)
_spec.loader.exec_module(_oracle)

NAN, NEG_INF, POS_INF = _oracle.NAN, _oracle.NEG_INF, _oracle.POS_INF
element_at = _oracle.element_at
validate_command = _oracle.validate_command
check_output = _oracle.check_output
dot_terms = _oracle.dot_terms
expected_dot = _oracle.expected_dot
