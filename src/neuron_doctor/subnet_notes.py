"""Advice for subnets whose own rules make the generic advice wrong.

Only the advice text changes here. Findings, causes, their codes, thresholds,
alerts and every measurement stay exactly as they are.

Subnet 32 (It's AI): its v5 rules retired the axon mechanism. The repository's
README (github.com/It-s-AI/llm-detection, read 1 Jan 2027) says validators no
longer query miners' axons; the subnet pays only the current king and the two
previous kings of two competitions (detector and humanizer, half each, split
85/10/5), published in signed leaderboards, and a competition with no king has its
half burned. In the recorded data the number of paid miners fell from about 240 to
2 on 31 Dec 2026.
"""

from __future__ import annotations

AXON_RETIRED: dict[int, dict[str, str]] = {
    32: {
        "since": "31 Dec 2026",
        "source": "https://github.com/It-s-AI/llm-detection",
    },
}

_WEIGHTS = ("On subnet 32, since its v5 rules (31 Dec 2026), validators no longer query "
            "miners' axons, so the port is not the cause. Only the current and the two "
            "previous kings of its detector and humanizer competitions are weighted; to "
            "earn, a miner has to win one of those competitions with a submitted model "
            "(see the subnet's miner guides on GitHub).")
_AXON = ("On subnet 32 no axon is needed since its v5 rules (31 Dec 2026): validators no "
         "longer query miners. It pays only the kings of its detector and humanizer "
         "competitions.")
_ADVICE = {
    "NO_VALIDATOR_WEIGHTS": _WEIGHTS,
    "NEW_MINER_NO_WEIGHTS_YET": _WEIGHTS,
    "VALIDATORS_NOT_WEIGHTING": _WEIGHTS,
    "AXON_NOT_SERVED": _AXON,
}
_EXPLANATION = {
    "VALIDATORS_NOT_WEIGHTING": (
        "On subnet 32 this is expected for every miner that is not a current or recent "
        "competition king: since its v5 rules (31 Dec 2026) validators weight only those, "
        "and no longer query axons."),
    "AXON_NOT_SERVED": (
        "No IP and port are registered for this hotkey. On subnet 32 this does not matter "
        "since its v5 rules (31 Dec 2026): validators no longer query miners."),
}


def advice(netuid: int, code: str, default: str) -> str:
    """The advice for ``code`` on ``netuid``: the subnet's own where it has one."""
    return _ADVICE[code] if netuid in AXON_RETIRED and code in _ADVICE else default


def explanation(netuid: int, code: str, default: str, generic_tail: str = "") -> str:
    """A cause's explanation: on subnets with their own rules, the generic reason
    (``generic_tail``, if it is part of ``default``) is replaced by the subnet's."""
    if netuid not in AXON_RETIRED or code not in _EXPLANATION:
        return default
    if generic_tail and default.endswith(generic_tail):
        return default[: -len(generic_tail)] + _EXPLANATION[code]
    return _EXPLANATION[code]
