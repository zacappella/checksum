# The synthetic example institutions live with the tests, not in the app; make them visible to the code under test.
from tests.example_institutions import register as _register_examples

_register_examples()
