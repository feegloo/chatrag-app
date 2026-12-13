"""Sentry data-collection options compatible with the supported SDK versions."""

from sentry_sdk.consts import DEFAULT_OPTIONS


def data_collection_options() -> dict[str, object]:
    """Keep the existing PII policy while using the non-deprecated option when available."""
    if "data_collection" not in DEFAULT_OPTIONS:
        return {"send_default_pii": True}
    # These settings match the SDK's legacy send_default_pii=True mapping.
    return {
        "data_collection": {
            "user_info": True,
            "cookies": {"mode": "denylist", "terms": []},
            "http_headers": {"request": {"mode": "denylist", "terms": []}},
            "http_bodies": ["incoming_request", "outgoing_request", "outgoing_response"],
            "url_query_params": {"mode": "denylist", "terms": []},
            "graphql": {"document": True, "variables": True},
            "gen_ai": {"inputs": True, "outputs": True},
            "database_query_data": True,
            "queues": True,
            "stack_frame_variables": True,
            "frame_context_lines": 5,
        }
    }
