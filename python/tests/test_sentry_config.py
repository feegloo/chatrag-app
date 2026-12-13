import warnings

from sentry_sdk import Client

from shared import sentry_config


def test_older_supported_sdk_keeps_existing_option(monkeypatch):
    monkeypatch.setattr(sentry_config, "DEFAULT_OPTIONS", {})
    assert sentry_config.data_collection_options() == {"send_default_pii": True}


def test_current_sdk_preserves_resolved_collection_policy():
    options = sentry_config.data_collection_options()
    if "data_collection" not in options:
        return  # The minimum supported SDK predates structured collection options.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        modern = Client(**options)
    assert not [warning for warning in caught if issubclass(warning.category, DeprecationWarning)]
    with warnings.catch_warnings(record=True):
        legacy = Client(send_default_pii=True)
    modern_policy = dict(modern.options["data_collection"])
    legacy_policy = dict(legacy.options["data_collection"])
    modern_policy.pop("provided_by_user")
    legacy_policy.pop("provided_by_user")
    assert modern_policy == legacy_policy
    modern.close()
    legacy.close()
