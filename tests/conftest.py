"""Workspace test scratch space compatible with Windows restricted tokens.

Python 3.14's mkdir(mode=0o700), used by pytest's normal tmp_path, installs a
user-only DACL that excludes this runner's sandbox SID. This fixture inherits the
workspace ACL instead. Production temporary-audio permissions are unchanged.
"""
from pathlib import Path
import shutil
import stat
import uuid

import os
TEST_ARTIFACTS = Path(__file__).resolve().parents[1] / '.test-artifacts'
gate_profile = os.environ.get('LOCALMIND_TEST_DATA_DIR')
if gate_profile and not Path(gate_profile).resolve().is_relative_to(TEST_ARTIFACTS.resolve()):
    raise ValueError('Gate pytest profile must be inside .test-artifacts')
os.environ['LOCALMIND_DATA_DIR'] = gate_profile or str(TEST_ARTIFACTS / 'user-data')

import pytest


@pytest.fixture(autouse=True)
def no_global_engine_process_in_unit_tests():
    """Lifespan tests must not discover/start the developer's real engine.

    Supervisor tests create explicit instances; real binaries use a separate,
    opt-in isolated integration run, never this CI singleton.
    """
    from localmind.ollama_runtime import runtime
    # Do not request pytest's monkeypatch fixture here: doing so changes teardown
    # order for tests whose temporary directory uses a patched os.scandir.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runtime, 'start', lambda: runtime.status())
        patch.setattr(runtime, 'close', lambda: None)
        patch.setattr(runtime, 'model_stores', lambda: {'candidates': [], 'choice_required': False})
        yield


@pytest.fixture
def offline_desktop_planner(monkeypatch):
    """Legacy HTTP regressions also exercise the safe planner-unavailable path.

    LLM-first protocol/execution is tested separately in test_llm_desktop*.py.
    No regression suite should contact a developer's live Ollama daemon.
    """
    import httpx
    from localmind import llm_planner
    def unavailable(*args, **kwargs):
        raise httpx.ConnectError('Deliberately offline planner for compatibility regression')
    monkeypatch.setattr(llm_planner, 'choose', unavailable)


def _remove_readonly_file(operation, path, exception_info):
    error = exception_info[1]
    if os.name != 'nt' or operation != os.unlink or not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    operation(path)


@pytest.fixture
def tmp_path():
    workspace = Path(__file__).resolve().parents[1]
    scratch = workspace / '.test-artifacts'
    scratch.mkdir(exist_ok=True)
    generated = scratch / uuid.uuid4().hex
    generated.mkdir()
    try:
        yield generated
    finally:
        # Both paths are server-generated; verify before recursive cleanup.
        if generated.resolve().parent == scratch.resolve() and generated.name.isalnum():
            shutil.rmtree(generated, onerror=_remove_readonly_file)
