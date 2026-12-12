"""Handle-based graph reads. A provider holds two independent cursors per conversation."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING, Any

from mindgraph import MindGraphError

from .results import ok, text

if TYPE_CHECKING:
    from .runtime import Runtime


_MOVES = ("search", "open", "around", "follow", "walk", "lookup", "context", "more", "check")
_FIELDS = (
    "query", "source", "node_types", "handles", "relations", "direction", "depth", "window", "rounds",
    "range", "name", "token", "text", "focus", "pin", "drop", "valid_at", "budget_tokens", "limit", "project_uid",
)


@dataclass
class _Tokens:
    working_set: str | None = field(default=None, repr=False)
    more: str | None = field(default=None, repr=False)
    lock: Lock = field(default_factory=Lock, repr=False)


class NavigationSessions:
    """Bounded like the MCP stdio server. No disk state or cross-profile sharing."""

    def __init__(self) -> None:
        self._by_session: OrderedDict[str, _Tokens] = OrderedDict()
        self._lock = Lock()

    def get(self, session: str) -> _Tokens:
        with self._lock:
            if session not in self._by_session:
                self._by_session[session] = _Tokens()
                if len(self._by_session) > 64:
                    self._by_session.popitem(last=False)
            self._by_session.move_to_end(session)
            return self._by_session[session]

    def drop(self, session: str) -> None:
        with self._lock:
            self._by_session.pop(session, None)


def _working_set(response: dict[str, Any], working: dict[str, Any], budget: int) -> str:
    groups = {k: working.get(k) or [] for k in ("entered", "kept", "left", "changed")}
    changes = ", ".join(f"{len(groups[k])} {k}" for k in ("entered", "kept", "left"))
    turn = f"turn {working.get('turn', '?')}" + (" (re-read)" if working.get("reread") else "")
    header = f"working set  ·  {turn}  ·  {changes}"
    if "used_tokens" in response:
        header += f"  ·  {response['used_tokens']} of {budget} tokens"
    lines = [header]
    if (working.get("strength") or {}).get("nothing_strong"):
        lines.extend(("", "Nothing in memory is strongly related to this."))
    for group, items in groups.items():
        if not items:
            continue
        lines.extend(("", group))
        shown = items[:8] if group == "kept" else items
        for item in shown:
            line = f"[{item.get('uid') or '?'}] {item.get('label') or ''}".rstrip()
            if group == "left":
                line += "    " + (item.get("reason") or "faded")
            elif group == "changed" and item.get("standing"):
                line += "    " + item["standing"]
            lines.append(line)
        if len(items) > len(shown):
            lines.append(f"… {len(items) - len(shown)} more")
    hidden = working.get("pins_not_shown")
    if hidden:
        lines.extend(("", f"{len(hidden)} pinned item(s) not shown"))
    if response.get("context_text"):
        lines.extend(("", response["context_text"].rstrip()))
    lines.extend(("", "steer: focus [handle] · pin [handle] · drop [handle] · widen (rounds)"))
    return text("\n".join(lines))


def _failure(code: str, message: str, **extra: Any) -> str:
    return ok({"error": message, "code": code, "retriable": False, **extra})


def _read(client: Any, move: str, args: dict[str, Any], held: _Tokens) -> str:
    body = {key: args[key] for key in _FIELDS if args.get(key) is not None}
    if move == "more" and "token" not in body:
        if not held.more:
            return _failure("nothing_to_continue", "There is no move to continue in this session. Repeat a move first.")
        body["token"] = held.more
    if move == "context" and args.get("new_session") is True:
        held.working_set = None
        body.pop("token", None)
    from_store = move == "context" and "token" not in body and held.working_set
    if from_store:
        body["token"] = held.working_set
    try:
        response = client.navigate(move, **body)
    except MindGraphError as exc:
        code = exc.body.get("code") if isinstance(exc.body, dict) else None
        if not from_store or code != "working_set_token_unreadable":
            raise
        # Only a locally held token can be discarded. Never override an explicit token.
        held.working_set = None
        if "text" not in body:
            raise
        del body["token"]
        response = client.navigate(move, **body)
    if not isinstance(response, dict):
        return _failure("incompatible_response", "The server returned no navigation result.")
    if move == "context":
        working = response.get("working_set") or {}
        token = working.get("token")
        if isinstance(token, str) and token:
            held.working_set = token
        return _working_set(response, working, body.get("budget_tokens", 2000))
    token = response.get("token")
    held.more = token if isinstance(token, str) and token else None
    return text(response["text"]) if response.get("text") else ok({k: v for k, v in response.items() if k != "token"})


def handle_navigate(rt: Runtime, args: dict[str, Any]) -> str:
    # Follow-ups copied from a server result can spell the move as "action".
    move = args.get("move") or args.get("action")
    if move not in _MOVES:
        return _failure("invalid_move", "move must be one of " + ", ".join(_MOVES))
    held = rt.navigation.get(rt.session_id)
    try:
        # Serialize dependent moves only within this conversation.
        with held.lock:
            return _read(rt.client, move, args, held)
    except MindGraphError as exc:
        if exc.status != 501:
            raise
        code = exc.body.get("code") if isinstance(exc.body, dict) else None
        return _failure(
            code or "move_not_built",
            f"The {move} move is unavailable on this server. To check a claim, use mindgraph_retrieve epistemic_support.",
            status=501,
        )
