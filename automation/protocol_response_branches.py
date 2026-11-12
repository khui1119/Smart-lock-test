"""Compatibility entry point for documented response selection."""

from automation.protocol_success_responses import normalize_success_responses


def normalize_response_branches(fields, evidence, examples):
    return normalize_success_responses(fields, evidence, examples)
