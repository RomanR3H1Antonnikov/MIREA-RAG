from src.infrastructure.llm.runtime import RuntimeSettings, build_llm


def test_local_is_default_even_if_cloud_key_exists(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key-never-used')
    config = RuntimeSettings(_env_file=None)
    assert config.mode == 'local'
    assert build_llm(config) is None


def test_offline_never_builds_generation_client():
    assert build_llm(RuntimeSettings(_env_file=None, mode='offline')) is None


def test_openrouter_requires_explicit_prototype_selection(monkeypatch):
    import src.infrastructure.llm.openrouter_llm as module
    sentinel = object()
    monkeypatch.setattr(module, 'OpenRouterLLMClient', lambda: sentinel)
    assert build_llm(RuntimeSettings(_env_file=None, mode='local', prototype_provider='openrouter')) is None
    assert build_llm(RuntimeSettings(_env_file=None, mode='offline', prototype_provider='openrouter')) is None
    assert build_llm(RuntimeSettings(_env_file=None, mode='prototype', prototype_provider='openrouter')) is sentinel
