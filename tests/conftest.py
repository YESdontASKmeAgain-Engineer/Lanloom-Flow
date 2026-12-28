import pytest

pytest_asyncio_loop_scope = "function"

def pytest_configure(config):
    config.addinivalue_line("filterwarnings", "ignore::pytest.PytestDeprecationWarning")
