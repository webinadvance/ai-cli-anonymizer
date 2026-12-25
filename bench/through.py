"""One request through an adapter, as the proxy does it, for tests and benchmarks."""
from zytto import adapters


def anonymize_request(body, engine, allow_images=False):
    adapters.load("claude").format.anonymize(body, engine, allow_images)
    return body


def codex_request(body, engine):
    return adapters.load("codex").format.anonymize(body, engine)


def agy_request(body, engine):
    return adapters.load("agy").format.anonymize(body, engine)


def claude_at(url):
    """The adapter of Claude Code with an invented provider."""
    adapter = type(adapters.load("claude"))()
    adapter.upstream = url
    return adapter
