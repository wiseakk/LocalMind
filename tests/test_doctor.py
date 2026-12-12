from localmind import doctor


def test_doctor_checks_actual_search_and_isolated_project():
    assert doctor.filesystem_test()
    if doctor.sys.platform == 'linux':
        assert doctor.workspace_test()


def test_doctor_search_uses_canonical_name_for_its_temporary_directory(tmp_path, monkeypatch):
    from pathlib import Path

    canonical = tmp_path / 'canonical'
    alias = tmp_path / 'alias'
    canonical.mkdir()
    alias.mkdir()

    class NoncanonicalPath(type(Path())):
        def resolve(self, strict=False):
            return canonical

    monkeypatch.setattr(doctor, 'Path', lambda _: NoncanonicalPath(alias))
    assert doctor.filesystem_test()
    assert not (alias / 'doctor-sample.txt').exists()


def test_windows_doctor_keeps_search_probe_outside_protected_appdata(tmp_path, monkeypatch):
    import tempfile
    from types import SimpleNamespace
    from localmind import personal_permissions

    protected = tmp_path / 'AppData'
    profile = tmp_path / 'profile'
    protected.mkdir()
    profile.mkdir()
    monkeypatch.setattr(doctor, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(personal_permissions, 'known_folder', lambda name: profile)
    monkeypatch.setattr(tempfile, 'tempdir', str(protected))
    assert doctor.filesystem_test()
    assert not list(profile.iterdir())
    assert not list(protected.iterdir())


def test_doctor_missing_components_keep_manual_checks_unverified(monkeypatch):
    def no_engine(*args):
        raise doctor.httpx.ConnectError('private address')
    monkeypatch.setattr(doctor, 'ollama_json', no_engine)
    monkeypatch.setattr(doctor, 'voice_status', lambda: {
        'profiles': [], 'default_profile': 'cpu-fast', 'tts_installed': False})
    monkeypatch.setattr(doctor, 'portal_owner', lambda: False)
    rows = {row['label']: row for row in doctor.inspect(run_tests=True)['checks']}
    assert rows['Локальный AI']['status'] == 'error'
    assert 'private address' not in str(rows)
    assert rows['Модель ассистента']['status'] == 'setup'
    assert rows['Микрофон и динамики']['status'] == 'unverified'
    assert 'Пробный ответ AI' not in rows
    assert 'Пробная озвучка' not in rows


def test_doctor_rejects_parallel_requests():
    import pytest
    doctor._slot.acquire()
    try:
        with pytest.raises(doctor.HTTPException) as error:
            doctor.doctor(doctor.DoctorRequest())
        assert error.value.status_code == 409
    finally:
        doctor._slot.release()


def test_memory_errors_have_actionable_message_without_raw_payload():
    import httpx
    import pytest
    from localmind.agent import ModelMemoryUnavailable, VisionUnavailable, _check_ollama_response

    for vision, expected in [(False, ModelMemoryUnavailable), (True, VisionUnavailable)]:
        payload = b'CUDA out of memory: /private/model'
        response = httpx.Response(500, content=payload, request=httpx.Request("POST", "http://127.0.0.1/api/chat"))
        with pytest.raises(expected, match='памяти') as error:
            _check_ollama_response(response, vision)
        assert '/private/model' not in str(error.value)
