#!/usr/bin/env python3
"""Cribbage — 2-player (human vs CPU) Plexi canvas app."""

from __future__ import annotations
import random
import itertools

from plexi_sdk import state
from plexi_sdk.effects import SetState, SetStatus, SetTitle
from plexi_sdk.events import KeyEvent, MouseEvent, Resize
from plexi_sdk.ui import AppBar, Canvas, CanvasCircle, CanvasRect, CanvasText, Column, FooterKeys

# ── Constants ─────────────────────────────────────────────────────────────────

# Viewport dimensions, owned by this app. The host reports them through the
# `init` size tuple and `Resize`; `plexi_sdk` neither declares nor maintains
# them, so they live here rather than as attributes stashed on the SDK module.
_canvas_width: float = 0.0
_canvas_height: float = 0.0

SUITS = ["♠️", "❤", "♦️", "♣️"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
WIN_SCORE = 121

C_BG       = "#181825"
C_SURFACE  = "#1e1e2e"
C_BORDER   = "#45475a"
C_TEXT     = "#cdd6f4"
C_MUTED    = "#6c7086"
C_ACCENT   = "#cba6f7"
C_GREEN    = "#a6e3a1"
C_RED      = "#f38ba8"
C_YELLOW   = "#f9e2af"
C_BLUE     = "#89b4fa"
C_SELECTED = "#313244"
C_HEARTS   = "#f38ba8"
C_SPADES   = "#cdd6f4"

# ── Card helpers ──────────────────────────────────────────────────────────────

def card_value(rank_idx):
    return min(rank_idx + 1, 10)

def card_str(card):
    r, s = card
    return f"{RANKS[r]}{SUITS[s]}"

def card_color(card):
    _, s = card
    return C_HEARTS if s in (1, 2) else C_SPADES

def _draw_heart(cmds, cx, cy, size, color):
    r = size * 0.34
    # Two bumps
    cmds.append(CanvasCircle(cx - r * 0.52, cy - r * 0.25, r, color))
    cmds.append(CanvasCircle(cx + r * 0.52, cy - r * 0.25, r, color))
    # Body filling the gap and tapering to a point
    cmds.append(CanvasRect(cx - r * 0.9, cy - r * 0.25, r * 1.8, r * 1.2, color))
    # Taper: shrinking rows toward the point
    steps = 6
    for i in range(steps):
        f = 1.0 - (i + 1) / steps
        row_w = r * 1.8 * f
        cmds.append(CanvasRect(cx - row_w / 2, cy - r * 0.25 + r * 1.2 + i * r * 0.22, row_w, r * 0.24, color))

def new_deck():
    deck = [(r, s) for r in range(13) for s in range(4)]
    random.shuffle(deck)
    return deck

# ── Scoring ───────────────────────────────────────────────────────────────────

def score_hand(hand, starter, is_crib=False):
    cards = hand + [starter]
    vals = [card_value(r) for r, s in cards]
    ranks = [r for r, s in cards]
    suits = [s for r, s in cards]
    breakdown = []
    total = 0

    # Fifteens
    fifteens = 0
    for size in range(2, 6):
        for combo in itertools.combinations(range(5), size):
            if sum(vals[i] for i in combo) == 15:
                fifteens += 1
    if fifteens:
        pts = fifteens * 2
        total += pts
        breakdown.append(f"{fifteens}x15={pts}")

    # Pairs
    pairs = 0
    for i, j in itertools.combinations(range(5), 2):
        if ranks[i] == ranks[j]:
            pairs += 1
    if pairs:
        pts = pairs * 2
        total += pts
        breakdown.append(f"{pairs}xpair={pts}")

    # Runs
    for size in range(5, 2, -1):
        found = []
        for combo in itertools.combinations(range(5), size):
            combo_ranks = sorted(ranks[i] for i in combo)
            if combo_ranks == list(range(combo_ranks[0], combo_ranks[0] + size)):
                found.append(combo)
        if found:
            pts = len(found) * size
            total += pts
            breakdown.append(f"{len(found)}xrun{size}={pts}")
            break

    # Flush
    hand_suits = [s for r, s in hand]
    if len(set(hand_suits)) == 1:
        if suits[4] == hand_suits[0]:
            total += 5
            breakdown.append("flush5=5")
        elif not is_crib:
            total += 4
            breakdown.append("flush4=4")

    # Nobs
    starter_suit = suits[4]
    for r, s in hand:
        if r == 10 and s == starter_suit:
            total += 1
            breakdown.append("nobs=1")

    return total, breakdown

def score_play_sequence(sequence):
    if not sequence:
        return 0, []
    total = 0
    reasons = []
    vals = [card_value(r) for r, s in sequence]
    count = sum(vals)

    if count == 15:
        total += 2
        reasons.append("fifteen")
    if count == 31:
        total += 2
        reasons.append("thirty-one")

    # Pairs at end
    if len(sequence) >= 2:
        tail_rank = sequence[-1][0]
        pair_count = 0
        for card in reversed(sequence):
            if card[0] == tail_rank:
                pair_count += 1
            else:
                break
        if pair_count >= 2:
            pair_pts = [0, 0, 2, 6, 12][pair_count]
            total += pair_pts
            pair_names = ["", "", "pair", "three of a kind", "four of a kind"]
            reasons.append(pair_names[pair_count])

    # Runs at end
    for size in range(min(len(sequence), 5), 2, -1):
        tail = sequence[-size:]
        tail_ranks = sorted(c[0] for c in tail)
        if tail_ranks == list(range(tail_ranks[0], tail_ranks[0] + size)):
            total += size
            reasons.append(f"run of {size}")
            break

    return total, reasons

# ── CPU logic ─────────────────────────────────────────────────────────────────

def cpu_choose_crib(hand):
    # Score each keep combination using a fixed set of representative starters
    # rather than random sampling — fast and deterministic
    SAMPLE_STARTERS = [
        (0, 0), (1, 0), (2, 0), (3, 0), (4, 0),   # A-5
        (5, 0), (6, 0), (7, 0), (8, 0), (9, 0),    # 6-10
        (10, 0), (11, 0), (12, 0),                  # J Q K
    ]
    best_score = -1
    best_discard = (0, 1)
    indices = list(range(len(hand)))
    for i, j in itertools.combinations(indices, 2):
        keep = [hand[k] for k in indices if k != i and k != j]
        score = sum(score_hand(keep, s)[0] for s in SAMPLE_STARTERS if s not in hand)
        if score > best_score:
            best_score = score
            best_discard = (i, j)
    return list(best_discard)

def cpu_play_card(hand, sequence, running_count):
    best_pts = -1
    best_idx = None
    for i, card in enumerate(hand):
        v = card_value(card[0])
        if running_count + v > 31:
            continue
        pts, _ = score_play_sequence(sequence + [card])
        if pts > best_pts or best_idx is None:
            best_pts = pts
            best_idx = i
    return best_idx

# ── State ──────────────────────────────────────────────────────────────────────

def blank():
    return {
        "screen": "menu",
        "phase": "deal",
        "dealer": 0,
        "player_score": 0,
        "cpu_score": 0,
        "deck": [],
        "player_hand": [],
        "cpu_hand": [],
        "crib": [],
        "starter": None,
        "selected": [],
        "play_sequence": [],
        "play_pile": [],
        "player_play_hand": [],
        "cpu_play_hand": [],
        "running_count": 0,
        "current_player": 0,
        "player_passed": False,
        "cpu_passed": False,
        "message": "Welcome to Cribbage!",
        "player_msg": "",
        "cpu_msg": "",
        "score_breakdown": [],
        "show_phase": "player",
        "last_score": 0,
        "show_scores": {},  # {"player": N, "cpu": N, "crib": N} as each is counted
        "player_pile": [],
        "cpu_pile": [],
        "peg_log": [],
        "peg_panel_open": False,
    }

def load():
    b = blank()
    return {k: state.get(k, v) for k, v in b.items()}

# ── Game logic ────────────────────────────────────────────────────────────────

def deal(d):
    deck = new_deck()
    player_hand = deck[:6]
    cpu_hand = deck[6:12]
    deck = deck[12:]
    dealer = int(d.get("dealer", 0))
    return {
        **d,
        "phase": "discard",
        "deck": deck,
        "player_hand": player_hand,
        "cpu_hand": cpu_hand,
        "crib": [],
        "starter": None,
        "selected": [],
        "play_sequence": [],
        "play_pile": [],
        "player_pile": [],
        "cpu_pile": [],
        "player_play_hand": [],
        "cpu_play_hand": [],
        "running_count": 0,
        "current_player": 1 - dealer,
        "player_passed": False,
        "cpu_passed": False,
        "player_msg": "",
        "cpu_msg": "",
        "message": "Select 2 cards to discard to the crib",
        "score_breakdown": [],
        "show_phase": "player",
        "peg_log": [],
    }

def do_discard(d):
    selected = list(d.get("selected", []))
    player_hand = list(d.get("player_hand", []))
    crib = list(d.get("crib", []))
    cpu_hand = list(d.get("cpu_hand", []))

    discards = [player_hand[i] for i in sorted(selected, reverse=True)]
    for i in sorted(selected, reverse=True):
        player_hand.pop(i)
    crib.extend(discards)

    cpu_discard_idx = cpu_choose_crib(cpu_hand)
    cpu_discards = [cpu_hand[i] for i in sorted(cpu_discard_idx, reverse=True)]
    for i in sorted(cpu_discard_idx, reverse=True):
        cpu_hand.pop(i)
    crib.extend(cpu_discards)

    deck = list(d.get("deck", []))
    starter = deck.pop(0)

    dealer = int(d.get("dealer", 0))
    player_score = int(d.get("player_score", 0))
    cpu_score = int(d.get("cpu_score", 0))
    msg = "Starter cut! Non-dealer leads pegging."
    if starter[0] == 10:  # Jack — his heels
        if dealer == 0:
            player_score = min(player_score + 2, WIN_SCORE)
            msg = "His heels! You score 2. Non-dealer leads."
        else:
            cpu_score = min(cpu_score + 2, WIN_SCORE)
            msg = "His heels! CPU scores 2. Non-dealer leads."

    lead = 1 - dealer
    d2 = {
        **d,
        "phase": "play",
        "player_hand": player_hand,
        "cpu_hand": cpu_hand,
        "crib": crib,
        "starter": starter,
        "deck": deck,
        "selected": [],
        "player_play_hand": list(player_hand),
        "cpu_play_hand": list(cpu_hand),
        "running_count": 0,
        "current_player": lead,
        "player_passed": False,
        "cpu_passed": False,
        "message": msg,
        "player_score": player_score,
        "cpu_score": cpu_score,
        "play_sequence": [],
        "play_pile": [],
        "player_pile": [],
        "cpu_pile": [],
    }
    w = check_winner(d2)
    if w:
        return w
    if lead == 1:
        return cpu_play_turn(d2)
    return d2

def check_winner(d):
    if int(d.get("player_score", 0)) >= WIN_SCORE:
        return {**d, "phase": "game_over", "message": "You win!"}
    if int(d.get("cpu_score", 0)) >= WIN_SCORE:
        return {**d, "phase": "game_over", "message": "CPU wins!"}
    return None

def play_card(d, card_idx):
    player_play_hand = list(d.get("player_play_hand", []))
    if card_idx >= len(player_play_hand):
        return d
    card = player_play_hand[card_idx]
    v = card_value(card[0])
    running_count = int(d.get("running_count", 0))
    if running_count + v > 31:
        return {**d, "message": "That exceeds 31! Press G to say Go."}

    player_play_hand.pop(card_idx)
    sequence = list(d.get("play_sequence", [])) + [card]
    pile = list(d.get("play_pile", [])) + [card]
    player_pile = list(d.get("player_pile", [])) + [card]
    running_count += v

    pts, reasons = score_play_sequence(sequence)
    player_score = int(d.get("player_score", 0)) + pts
    pmsg = f"You play {card_str(card)}"
    if pts:
        pmsg += f"  +{pts} ({', '.join(reasons)})!"

    peg_log = list(d.get("peg_log", []))
    peg_log.append({"who": "You", "card": card_str(card), "pts": pts, "reasons": reasons, "count": running_count})

    d2 = {
        **d,
        "player_play_hand": player_play_hand,
        "play_sequence": sequence,
        "play_pile": pile,
        "player_pile": player_pile,
        "running_count": running_count,
        "player_score": player_score,
        "current_player": 1,
        "player_passed": False,
        "player_msg": pmsg,
        "message": pmsg,
        "peg_log": peg_log,
    }
    w = check_winner(d2)
    if w:
        return w

    if running_count == 31:
        # 31 resets the sub-round; CPU leads the next fresh sequence
        d2 = {**d2, "play_sequence": [], "running_count": 0,
               "player_passed": False, "cpu_passed": False,
               "play_pile": [], "player_pile": [], "cpu_pile": []}
        if not d2.get("player_play_hand") and not d2.get("cpu_play_hand"):
            return check_winner(d2) or advance_to_show(d2)
        return cpu_play_turn(d2)

    if not d2.get("player_play_hand") and not d2.get("cpu_play_hand"):
        player_score2 = int(d2.get("player_score", 0)) + 1
        log2 = list(d2.get("peg_log", []))
        log2.append({"who": "You", "card": None, "pts": 1, "reasons": ["last card"], "count": running_count})
        d2 = {**d2, "player_score": player_score2, "peg_log": log2, "player_msg": pmsg + "  +1 last card", "message": pmsg + "  +1 last card"}
        w = check_winner(d2)
        return w if w else advance_to_show(d2)

    return cpu_play_turn(d2)

def cpu_play_turn(d):
    cpu_just_played = False  # did CPU play at least once in this call?
    while True:
        cpu_play_hand = list(d.get("cpu_play_hand", []))
        running_count = int(d.get("running_count", 0))
        current_player = int(d.get("current_player", 1))
        player_passed = bool(d.get("player_passed", False))

        if current_player != 1:
            break

        # Both hands empty — nothing to do
        if not d.get("player_play_hand") and not cpu_play_hand:
            return advance_to_show(d)

        idx = cpu_play_card(cpu_play_hand, list(d.get("play_sequence", [])), running_count)
        if idx is None:
            if cpu_just_played:
                # CPU played last in this call but now can't continue — CPU gets the Go point
                cpu_score = int(d.get("cpu_score", 0)) + 1
                go_log = list(d.get("peg_log", []))
                go_log.append({"who": "CPU", "card": None, "pts": 1, "reasons": ["last card"], "count": int(d.get("running_count", 0))})
                d = {
                    **d,
                    "play_sequence": [],
                    "running_count": 0,
                    "player_passed": False,
                    "cpu_passed": False,
                    "play_pile": [],
                    "player_pile": [],
                    "cpu_pile": [],
                    "cpu_score": cpu_score,
                    "current_player": 0,
                    "cpu_msg": "Go!  +1 (last card)",
                    "message": "Go! CPU gets 1. New round.",
                    "peg_log": go_log,
                }
                w = check_winner(d)
                if w:
                    return w
                if not d.get("player_play_hand") and not d.get("cpu_play_hand"):
                    return advance_to_show(d)
                break
            elif player_passed or not d.get("player_play_hand"):
                # Player passed (or has no cards) and CPU can't play — player played last, player gets +1
                player_score = int(d.get("player_score", 0)) + 1
                go_log2 = list(d.get("peg_log", []))
                go_log2.append({"who": "You", "card": None, "pts": 1, "reasons": ["last card"], "count": int(d.get("running_count", 0))})
                d = {
                    **d,
                    "play_sequence": [],
                    "running_count": 0,
                    "player_passed": False,
                    "cpu_passed": False,
                    "play_pile": [],
                    "player_pile": [],
                    "cpu_pile": [],
                    "player_score": player_score,
                    "current_player": 0,
                    "player_msg": "Go!  +1 (last card)",
                    "message": "Go! You get 1. New round.",
                    "peg_log": go_log2,
                }
                w = check_winner(d)
                if w:
                    return w
                if not d.get("player_play_hand") and not d.get("cpu_play_hand"):
                    return advance_to_show(d)
                break
            else:
                d = {**d, "cpu_passed": True, "current_player": 0, "cpu_msg": "CPU says Go!", "message": "CPU says Go! Play or press G."}
                break
        else:
            card = cpu_play_hand[idx]
            v = card_value(card[0])
            cpu_play_hand.pop(idx)
            sequence = list(d.get("play_sequence", [])) + [card]
            pile = list(d.get("play_pile", [])) + [card]
            cpu_pile = list(d.get("cpu_pile", [])) + [card]
            running_count += v
            pts, reasons = score_play_sequence(sequence)
            cpu_score = int(d.get("cpu_score", 0)) + pts
            cmsg = f"CPU plays {card_str(card)}"
            if pts:
                cmsg += f"  +{pts} ({', '.join(reasons)})!"
            cpu_peg_log = list(d.get("peg_log", []))
            cpu_peg_log.append({"who": "CPU", "card": card_str(card), "pts": pts, "reasons": reasons, "count": running_count})
            d = {
                **d,
                "cpu_play_hand": cpu_play_hand,
                "play_sequence": sequence,
                "play_pile": pile,
                "cpu_pile": cpu_pile,
                "running_count": running_count,
                "cpu_score": cpu_score,
                "current_player": 0,
                "cpu_passed": False,
                "cpu_msg": cmsg,
                "message": cmsg,
                "peg_log": cpu_peg_log,
            }
            cpu_just_played = True
            w = check_winner(d)
            if w:
                return w
            if running_count == 31:
                # 31 resets sub-round
                d = {**d, "play_sequence": [], "running_count": 0,
                     "player_passed": False, "cpu_passed": False,
                     "play_pile": [], "player_pile": [], "cpu_pile": []}
                cpu_just_played = False
                if not d.get("player_play_hand") and not d.get("cpu_play_hand"):
                    return check_winner(d) or advance_to_show(d)
                if not d.get("player_play_hand"):
                    d = {**d, "current_player": 1}
                    break
                break  # player leads next sub-round
            if not d.get("player_play_hand") and not d.get("cpu_play_hand"):
                cpu_score2 = int(d.get("cpu_score", 0)) + 1
                last_log = list(d.get("peg_log", []))
                last_log.append({"who": "CPU", "card": None, "pts": 1, "reasons": ["last card"], "count": running_count})
                d = {**d, "cpu_score": cpu_score2, "peg_log": last_log, "cpu_msg": cmsg + "  +1 last card", "message": cmsg + "  +1 last card", "current_player": 1}
                w = check_winner(d)
                if w:
                    return w
                return d  # pause so user sees last card; Space will advance to count
            if not d.get("player_play_hand"):
                # Player has no cards — pause after each card so player can watch
                d = {**d, "current_player": 1}
                break
            break

    return d

def player_go(d):
    cpu_passed = bool(d.get("cpu_passed", False))
    if cpu_passed:
        cpu_score = int(d.get("cpu_score", 0)) + 1
        go_log = list(d.get("peg_log", []))
        go_log.append({"who": "CPU", "card": None, "pts": 1, "reasons": ["go"], "count": int(d.get("running_count", 0))})
        d2 = {
            **d,
            "play_sequence": [],
            "running_count": 0,
            "player_passed": False,
            "cpu_passed": False,
            "play_pile": [],
            "player_pile": [],
            "cpu_pile": [],
            "cpu_score": cpu_score,
            "current_player": 0,
            "player_msg": "You say Go!",
            "cpu_msg": "Go!  +1 (last card)",
            "message": "Go! CPU gets 1. New round.",
            "peg_log": go_log,
        }
        w = check_winner(d2)
        if w:
            return w
        if not d2.get("player_play_hand") and not d2.get("cpu_play_hand"):
            return advance_to_show(d2)
        return d2
    else:
        d2 = {**d, "player_passed": True, "current_player": 1, "player_msg": "You say Go!", "message": "You say Go! CPU plays."}
        return cpu_play_turn(d2)

def advance_to_show(d):
    return {**d, "phase": "count_prompt", "message": "Pegging complete!"}

def _do_advance_to_show(d):
    d1 = {**d, "phase": "show", "show_phase": "player", "show_scores": {}, "score_breakdown": []}
    d2 = _score_show_phase(d1, "player")
    return check_winner(d2) or d2

def _score_show_phase(d, show_phase):
    show_scores = dict(d.get("show_scores", {}))
    starter = d.get("starter")
    dealer = int(d.get("dealer", 0))
    if show_phase == "player":
        hand = list(d.get("player_hand", []))
        pts, breakdown = score_hand(hand, starter)
        show_scores["player"] = pts
        return {**d, "player_score": int(d.get("player_score", 0)) + pts,
                "score_breakdown": breakdown, "message": f"Your hand scores {pts}!",
                "show_scores": show_scores, "show_phase": "player"}
    if show_phase == "cpu":
        hand = list(d.get("cpu_hand", []))
        pts, breakdown = score_hand(hand, starter)
        show_scores["cpu"] = pts
        return {**d, "cpu_score": int(d.get("cpu_score", 0)) + pts,
                "score_breakdown": breakdown, "message": f"CPU hand scores {pts}.",
                "show_scores": show_scores, "show_phase": "cpu"}
    if show_phase == "crib":
        crib = list(d.get("crib", []))
        pts, breakdown = score_hand(crib, starter, is_crib=True)
        show_scores["crib"] = pts
        if dealer == 0:
            d2 = {**d, "player_score": int(d.get("player_score", 0)) + pts}
        else:
            d2 = {**d, "cpu_score": int(d.get("cpu_score", 0)) + pts}
        return {**d2, "score_breakdown": breakdown, "show_scores": show_scores,
                "message": f"Crib scores {pts}.", "show_phase": "crib"}
    return d

def do_show(d):
    return _advance_show(d)

def _advance_show(d):
    show_phase = str(d.get("show_phase", "player"))
    dealer = int(d.get("dealer", 0))
    if show_phase == "player":
        d2 = _score_show_phase({**d, "show_phase": "cpu", "score_breakdown": []}, "cpu")
        return check_winner(d2) or d2
    if show_phase == "cpu":
        d2 = _score_show_phase({**d, "show_phase": "crib", "score_breakdown": []}, "crib")
        return check_winner(d2) or d2
    if show_phase == "crib":
        d2 = {**d, "phase": "deal", "dealer": 1 - dealer}
        winner = check_winner(d2)
        if winner:
            return winner
        return deal(d2)
    return d

# ── Init / Update / View ──────────────────────────────────────────────────────

def init(size, args):
    global _canvas_width, _canvas_height
    _canvas_width, _canvas_height = size
    effects = [SetTitle("Cribbage"), SetStatus("Cribbage vs CPU")]
    if state.get("screen") is None:
        effects.append(SetState(blank()))
    return effects

def update(event):
    global _canvas_width, _canvas_height
    if isinstance(event, Resize):
        _canvas_width = event.width
        _canvas_height = event.height
        return []
    if isinstance(event, MouseEvent):
        if not event.pressed:
            return []
        return _mouse(load(), event.x, event.y)
    if isinstance(event, KeyEvent):
        if not event.pressed:
            return []
        return _key(load(), event.key)
    return []

def _key(d, key):
    screen = str(d.get("screen", "menu"))
    phase = str(d.get("phase", "deal"))

    if key == "q":
        return [SetState(blank()), SetStatus("Cribbage vs CPU")]

    if key == "l" and str(d.get("phase", "")) in ("play", "count_prompt", "show"):
        return [SetState({"peg_panel_open": not bool(d.get("peg_panel_open", False))})]

    if screen == "menu":
        if key in ("enter", "space"):
            d2 = deal({**blank(), "screen": "game"})
            return [SetState(d2), SetStatus("Deal!")]
        return []

    if phase == "discard":
        if key in ("enter", "space"):
            if len(list(d.get("selected", []))) == 2:
                d2 = do_discard(d)
                return [SetState(d2), SetStatus(d2["message"])]
            return [SetStatus("Select exactly 2 cards first")]
        if key in "123456":
            idx = int(key) - 1
            if idx < len(list(d.get("player_hand", []))):
                selected = list(d.get("selected", []))
                if idx in selected:
                    selected.remove(idx)
                elif len(selected) < 2:
                    selected.append(idx)
                return [SetState({"selected": selected})]
        return []

    if phase == "play":
        if int(d.get("current_player", 0)) == 1 and not d.get("player_play_hand"):
            if key in ("enter", "space"):
                if not d.get("cpu_play_hand"):
                    d2 = {**_do_advance_to_show(d), "peg_panel_open": False}
                else:
                    d2 = {**cpu_play_turn(d), "peg_panel_open": False}
                return [SetState(d2), SetStatus(d2["message"])]
            return []
        if int(d.get("current_player", 0)) != 0:
            return []
        if key == "g":
            running = int(d.get("running_count", 0))
            can_play = any(running + card_value(c[0]) <= 31 for c in list(d.get("player_play_hand", [])))
            if can_play:
                return []
            d2 = player_go(d)
            return [SetState(d2), SetStatus(d2["message"])]
        if key in "1234":
            idx = int(key) - 1
            if idx < len(list(d.get("player_play_hand", []))):
                d2 = play_card(d, idx)
                return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "count_prompt":
        if key in ("enter", "space", "n"):
            d2 = {**_do_advance_to_show(d), "peg_panel_open": False}
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "show":
        if key in ("enter", "n"):
            d2 = do_show(d)
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "deal":
        if key in ("enter", "space", "d"):
            d2 = deal(d)
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "game_over":
        if key in ("enter", "space", "r"):
            d2 = deal({**blank(), "screen": "game"})
            return [SetState(d2), SetStatus("New game!")]
        return []

    return []

def _mouse(d, x, y):
    screen = str(d.get("screen", "menu"))
    phase = str(d.get("phase", "deal"))

    if screen == "menu":
        w, h = _canvas_width, _canvas_height
        bx = (w - 200) / 2
        by = h / 2 + 10
        if bx <= x <= bx + 200 and by <= y <= by + 50:
            d2 = deal({**blank(), "screen": "game"})
            return [SetState(d2), SetStatus("Deal!")]
        return []

    if phase == "discard":
        hit = _hit_card(d, x, y, "player_hand")
        if hit is not None:
            selected = list(d.get("selected", []))
            if hit in selected:
                selected.remove(hit)
            elif len(selected) < 2:
                selected.append(hit)
            return [SetState({"selected": selected})]
        bx, by, bw, bh = _confirm_btn_rect()
        if bx <= x <= bx + bw and by <= y <= by + bh:
            if len(list(d.get("selected", []))) == 2:
                d2 = do_discard(d)
                return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "play":
        if int(d.get("current_player", 0)) != 0:
            return []
        hit = _hit_card(d, x, y, "player_play_hand")
        if hit is not None:
            d2 = play_card(d, hit)
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase == "count_prompt":
        return []

    if phase == "show":
        panel_h = CARD_H + 165.0
        panel_y = (_canvas_height - panel_h) / 2
        btn_y = panel_y + panel_h - 48
        if _canvas_width / 2 - 90 <= x <= _canvas_width / 2 + 90 and btn_y <= y <= btn_y + 34:
            d2 = do_show(d)
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    if phase in ("deal", "game_over"):
        bx, by, bw, bh = _confirm_btn_rect()
        if bx <= x <= bx + bw and by <= y <= by + bh:
            d2 = deal({**blank(), "screen": "game"} if phase == "game_over" else d)
            return [SetState(d2), SetStatus(d2["message"])]
        return []

    return []

# ── Layout helpers ─────────────────────────────────────────────────────────────

CARD_W = 52.0
CARD_H = 76.0
CARD_GAP = 8.0

def _hand_x_start(n):
    total = n * CARD_W + (n - 1) * CARD_GAP
    return (_canvas_width - total) / 2

def _confirm_btn_rect():
    w, h = _canvas_width, _canvas_height
    bw, bh = 160.0, 40.0
    return (w - bw) / 2, h - 70.0, bw, bh

def _hit_card(d, x, y, hand_key):
    hand = list(d.get(hand_key, []))
    if not hand:
        return None
    cy = _canvas_height - 160.0
    sx = _hand_x_start(len(hand))
    for i in range(len(hand)):
        cx = sx + i * (CARD_W + CARD_GAP)
        if cx <= x <= cx + CARD_W and cy <= y <= cy + CARD_H:
            return i
    return None

PEG_PANEL_W = 180.0

# ── Drawing ───────────────────────────────────────────────────────────────────

def view():
    d = load()
    screen = str(d.get("screen", "menu"))
    phase = str(d.get("phase", "deal"))

    if screen == "menu":
        footer = FooterKeys([("enter", "start")])
    elif phase == "discard":
        footer = FooterKeys([("1-6", "select card"), ("enter", "confirm"), ("q", "quit")])
    elif phase == "play":
        footer = FooterKeys([("1-4", "play"), ("g", "go"), ("l", "peg log"), ("q", "quit")])
    elif phase == "count_prompt":
        footer = FooterKeys([("enter", "count cards"), ("l", "peg log"), ("q", "quit")])
    elif phase == "show":
        footer = FooterKeys([("enter", "next"), ("l", "peg log"), ("q", "quit")])
    elif phase == "game_over":
        footer = FooterKeys([("r", "new game"), ("q", "quit")])
    else:
        footer = FooterKeys([("enter", "deal"), ("q", "quit")])

    return Column([
        AppBar("Cribbage"),
        Canvas(_draw(d), width=_canvas_width, height=100.0, grow=True),
        footer,
    ], padding=0, gap=0, grow=True)

def _draw(d):
    if _canvas_width <= 0 or _canvas_height <= 0:
        return []
    if str(d.get("screen", "menu")) == "menu":
        return _draw_menu()
    return _draw_game(d)

def _draw_menu():
    w, h = _canvas_width, _canvas_height
    cmds: list = []
    cmds.append(CanvasText(w/2, h/2 - 80, "CRIBBAGE", size=42.0, color=C_ACCENT, bold=True, align="center_center"))
    cmds.append(CanvasText(w/2, h/2 - 35, "vs CPU  ·  First to 121", size=14.0, color=C_MUTED, align="center_center"))
    bx = (w - 200) / 2
    by = h / 2 + 10
    cmds.append(CanvasRect(bx, by, 200, 50, C_ACCENT, radius=8.0))
    cmds.append(CanvasText(w/2, by + 25, "Start Game", size=18.0, color=C_BG, bold=True, align="center_center"))
    return cmds

def _draw_card(cmds, x, y, card, selected=False, face_up=True, scale=1.0):
    w = CARD_W * scale
    h = CARD_H * scale
    border = C_ACCENT if selected else C_BORDER
    bg = "#2a2a3a" if selected else C_SURFACE
    cmds.append(CanvasRect(x - 1, y - 1, w + 2, h + 2, border, radius=6.0))
    cmds.append(CanvasRect(x, y, w, h, bg, radius=5.0))
    if not face_up:
        cmds.append(CanvasRect(x + 3, y + 3, w - 6, h - 6, "#313244", radius=3.0))
        return
    r, s = card
    col = card_color(card)
    rank = RANKS[r]
    suit = SUITS[s]
    fs = 13.0 * scale
    corner_suit_size = 14.0 * scale
    center_suit_size = 20.0 * scale
    is_heart = suit == "❤"
    corner_size = (corner_suit_size - 3.0) if is_heart else corner_suit_size
    center_size = (center_suit_size - 5.0) if is_heart else center_suit_size
    cmds.append(CanvasText(x + 4, y + 5, rank, size=fs, color=col, bold=True))
    cmds.append(CanvasText(x + 4, y + 5 + fs + 1, suit, size=corner_size, color=col))
    cmds.append(CanvasText(x + w / 2, y + h / 2, suit, size=center_size, color=col, align="center_center"))

def _draw_game(d):
    cmds: list = []
    w, h = _canvas_width, _canvas_height
    phase = str(d.get("phase", "deal"))
    dealer = int(d.get("dealer", 0))
    player_score = int(d.get("player_score", 0))
    cpu_score = int(d.get("cpu_score", 0))
    message = str(d.get("message", ""))
    starter = d.get("starter")

    _draw_scores(cmds, w, h, player_score, cpu_score, dealer)

    if phase in ("discard", "play", "count_prompt"):
        _draw_crib_area(cmds, w, h, dealer, list(d.get("crib", [])))

    if phase not in ("count_prompt", "show"):
        cmds.append(CanvasText(w / 2, 62.0, message, size=13.0, color=C_YELLOW, align="center_center"))

    breakdown = list(d.get("score_breakdown", []))
    if breakdown and phase == "show":
        cmds.append(CanvasText(w / 2, 78.0, "  ·  ".join(breakdown), size=10.0, color=C_MUTED, align="center_center"))

    # Starter — left side, only shown after discard phase
    if starter and phase != "discard":
        sx = 18.0
        sy = h / 2 - CARD_H / 2 - 10
        _draw_card(cmds, sx, sy, starter)

    # CPU area (discard phase only — show phase draws its own layout)
    if phase == "discard":
        cpu_hand = list(d.get("cpu_hand", []))
        cy = 104.0
        sx = _hand_x_start(len(cpu_hand))
        cmds.append(CanvasText(w / 2, cy - 14, f"CPU Hand ({len(cpu_hand)})", size=10.0, color=C_MUTED, align="center_center"))
        for i, card in enumerate(cpu_hand):
            cx = sx + i * (CARD_W + CARD_GAP)
            _draw_card(cmds, cx, cy, card, face_up=False)

    elif phase in ("play", "count_prompt"):
        cpu_play = list(d.get("cpu_play_hand", []))
        cy = 104.0
        n = max(len(cpu_play), 1)
        sx = _hand_x_start(n)
        cpu_label = "CPU's Hand" if phase == "count_prompt" else f"CPU ({len(cpu_play)} cards)"
        cmds.append(CanvasText(w / 2, cy - 14, cpu_label, size=10.0, color=C_MUTED, align="center_center"))
        for i in range(len(cpu_play)):
            cx = sx + i * (CARD_W + CARD_GAP)
            _draw_card(cmds, cx, cy, None, face_up=False)

        running = int(d.get("running_count", 0))
        cpu_pile_cards = list(d.get("cpu_pile", []))
        player_pile_cards = list(d.get("player_pile", []))
        PILE_SCALE = 1.15
        STACK_OFFSET = 14.0
        sw = CARD_W * PILE_SCALE
        sh = CARD_H * PILE_SCALE
        mid_y = h / 2 - sh / 2 - 10

        # CPU stack — left of center
        if cpu_pile_cards:
            n = len(cpu_pile_cards)
            cpu_stack_x = w / 2 - sw - 50 - (n - 1) * STACK_OFFSET
            for i, card in enumerate(cpu_pile_cards):
                _draw_card(cmds, cpu_stack_x + i * STACK_OFFSET, mid_y, card, scale=PILE_SCALE)

        # Player stack — right of center
        if player_pile_cards:
            n = len(player_pile_cards)
            player_stack_x = w / 2 + 50
            for i, card in enumerate(player_pile_cards):
                _draw_card(cmds, player_stack_x + i * STACK_OFFSET, mid_y, card, scale=PILE_SCALE)

        # Count badge in center
        if cpu_pile_cards or player_pile_cards:
            cmds.append(CanvasRect(w/2 - 20, mid_y + sh/2 - 14, 40, 28, C_SURFACE, radius=6.0))
            cmds.append(CanvasText(w/2, mid_y + sh/2, str(running), size=16.0, color=C_YELLOW, bold=True, align="center_center"))

        if phase == "play":
            # CPU play message — below CPU hand row
            cpu_msg = str(d.get("cpu_msg", ""))
            if cpu_msg:
                cmds.append(CanvasText(w / 2, cy + CARD_H + 14, cpu_msg, size=10.0, color=C_MUTED, align="center_center"))

            cur = int(d.get("current_player", 0))
            if cur == 1:
                if not d.get("player_play_hand"):
                    if not d.get("cpu_play_hand"):
                        cmds.append(CanvasText(w / 2, h - 110.0, "Press Enter to Count Points", size=11.0, color=C_ACCENT, align="center_center"))
                    else:
                        cmds.append(CanvasText(w / 2, h - 110.0, "Press Enter to continue →", size=11.0, color=C_ACCENT, align="center_center"))
                else:
                    cmds.append(CanvasText(w / 2, h - 110.0, "CPU thinking...", size=11.0, color=C_MUTED, align="center_center"))


    # Player hand area
    if phase == "discard":
        hand = list(d.get("player_hand", []))
        selected = list(d.get("selected", []))
        cy = h - 160.0
        sx = _hand_x_start(len(hand))
        cmds.append(CanvasText(w / 2, cy - 14, "Your Hand — pick 2 to discard", size=10.0, color=C_TEXT, align="center_center"))
        for i, card in enumerate(hand):
            cx = sx + i * (CARD_W + CARD_GAP)
            sel = i in selected
            oy2 = -12.0 if sel else 0.0
            _draw_card(cmds, cx, cy + oy2, card, selected=sel)
            cmds.append(CanvasText(cx + CARD_W / 2, cy + CARD_H + 6, str(i + 1), size=9.0, color=C_MUTED, align="center_center"))

        bx, by, bw, bh = _confirm_btn_rect()
        ready = len(selected) == 2
        btn_col = C_GREEN if ready else C_BORDER
        cmds.append(CanvasRect(bx, by, bw, bh, btn_col, radius=6.0))
        cmds.append(CanvasText(bx + bw / 2, by + bh / 2, "Confirm Discard", size=13.0,
                               color=C_BG if ready else C_MUTED, bold=ready, align="center_center"))

    elif phase in ("play", "count_prompt"):
        hand = list(d.get("player_play_hand", []))
        running = int(d.get("running_count", 0))
        cur = int(d.get("current_player", 0))
        cy = h - 160.0
        sx = _hand_x_start(max(len(hand), 1))
        cmds.append(CanvasText(w / 2, cy - 14, "Your Play Hand", size=10.0, color=C_TEXT, align="center_center"))
        for i, card in enumerate(hand):
            cx = sx + i * (CARD_W + CARD_GAP)
            can = running + card_value(card[0]) <= 31
            _draw_card(cmds, cx, cy, card, selected=(cur == 0 and can))
            cmds.append(CanvasText(cx + CARD_W / 2, cy + CARD_H + 6, str(i + 1), size=9.0,
                                   color=C_TEXT if can else C_MUTED, align="center_center"))
        if phase == "play":
            player_msg = str(d.get("player_msg", ""))
            if player_msg:
                cmds.append(CanvasText(w / 2, cy + CARD_H + 22, player_msg, size=10.0, color=C_MUTED, align="center_center"))

    elif phase == "show":
        show_phase = str(d.get("show_phase", "player"))
        show_scores = dict(d.get("show_scores", {}))
        crib_owner = "Your" if dealer == 0 else "CPU"

        if show_phase == "player":
            active_hand = list(d.get("player_hand", []))
            label = "Your Hand"
        elif show_phase == "cpu":
            active_hand = list(d.get("cpu_hand", []))
            label = "CPU's Hand"
        else:
            active_hand = list(d.get("crib", []))
            label = f"{crib_owner} Crib"

        # All 5 cards: hand + starter
        all_cards = active_hand + ([starter] if starter else [])
        n = len(all_cards)
        total_w = n * CARD_W + (n - 1) * CARD_GAP
        panel_pad = 28.0
        panel_w = min(total_w + panel_pad * 2, w - 40)
        panel_h = CARD_H + 165.0
        panel_x = (w - panel_w) / 2
        panel_y = (h - panel_h) / 2

        # Dim entire background
        cmds.append(CanvasRect(0, 0, w, h, "#000000bb"))

        # Modal panel
        cmds.append(CanvasRect(panel_x - 2, panel_y - 2, panel_w + 4, panel_h + 4, C_BORDER, radius=14.0))
        cmds.append(CanvasRect(panel_x, panel_y, panel_w, panel_h, "#1e1e2e", radius=12.0))

        # Label
        cmds.append(CanvasText(w / 2, panel_y + 18, label, size=14.0, color=C_YELLOW, bold=True, align="center_center"))

        # Cards centered in panel, starter separated with a gap
        cards_x = (w - total_w) / 2
        cards_y = panel_y + 38.0
        for i, card in enumerate(all_cards):
            gap = CARD_GAP + 12.0 if i == len(active_hand) else CARD_GAP
            cx = cards_x + i * (CARD_W + CARD_GAP) + (12.0 if i >= len(active_hand) else 0)
            is_starter = i == len(active_hand)
            _draw_card(cmds, cx, cards_y, card, selected=is_starter)

        # Score
        pts = show_scores.get(show_phase)
        score_y = cards_y + CARD_H + 18
        if pts is not None:
            cmds.append(CanvasText(w / 2, score_y, str(pts) + " pts", size=22.0, color=C_GREEN, bold=True, align="center_center"))
            breakdown = list(d.get("score_breakdown", []))
            if breakdown:
                cmds.append(CanvasText(w / 2, score_y + 30, "  ·  ".join(breakdown), size=10.0, color=C_MUTED, align="center_center"))

        # Next button
        btn_y = panel_y + panel_h - 48
        if show_phase == "player":
            lbl = "CPU Hand →"
        elif show_phase == "cpu":
            lbl = "Count Crib →"
        else:
            lbl = "New Hand →"
        cmds.append(CanvasRect(w / 2 - 90, btn_y, 180, 34, C_ACCENT, radius=6.0))
        cmds.append(CanvasText(w / 2, btn_y + 17, lbl, size=12.0, color=C_BG, bold=True, align="center_center"))

    elif phase == "deal":
        dealer_lbl = "You are" if dealer == 0 else "CPU is"
        cmds.append(CanvasText(w / 2, h / 2 + 60, f"{dealer_lbl} the dealer", size=14.0, color=C_MUTED, align="center_center"))
        bx, by, bw, bh = _confirm_btn_rect()
        cmds.append(CanvasRect(bx, by, bw, bh, C_ACCENT, radius=6.0))
        cmds.append(CanvasText(bx + bw / 2, by + bh / 2, "Deal Cards", size=14.0, color=C_BG, bold=True, align="center_center"))

    elif phase == "game_over":
        msg = str(d.get("message", "Game Over"))
        cmds.append(CanvasRect(w/2 - 160, h/2 - 60, 320, 120, "#000000cc", radius=12.0))
        cmds.append(CanvasText(w/2, h/2 - 20, msg, size=28.0, color=C_GREEN, bold=True, align="center_center"))
        cmds.append(CanvasText(w/2, h/2 + 14, f"You: {player_score}  CPU: {cpu_score}", size=14.0, color=C_TEXT, align="center_center"))
        bx, by, bw, bh = _confirm_btn_rect()
        cmds.append(CanvasRect(bx, by, bw, bh, C_ACCENT, radius=6.0))
        cmds.append(CanvasText(bx + bw / 2, by + bh / 2, "New Game", size=14.0, color=C_BG, bold=True, align="center_center"))

    if phase == "count_prompt":
        cmds.append(CanvasText(w / 2, h - 110.0, "Press Enter to Count Points", size=11.0, color=C_ACCENT, align="center_center"))

    _draw_peg_panel(cmds, d, w, h)

    return cmds

def _draw_peg_panel(cmds, d, w, h):
    phase = str(d.get("phase", ""))
    if phase not in ("play", "count_prompt", "show"):
        return
    if not bool(d.get("peg_panel_open", False)):
        return

    peg_log = list(d.get("peg_log", []))
    px = w - PEG_PANEL_W
    py = 182.0
    ph = h - py - 186.0

    cmds.append(CanvasRect(px - 1, py, PEG_PANEL_W + 1, ph, C_BORDER))
    cmds.append(CanvasRect(px, py, PEG_PANEL_W, ph, "#16161e"))
    cmds.append(CanvasText(px + PEG_PANEL_W / 2, py + 13, "Pegging  ·  By Card", size=9.5, color=C_YELLOW, bold=True, align="center_center"))
    cmds.append(CanvasRect(px, py + 23, PEG_PANEL_W, 1, C_BORDER))

    EH = 19.0
    list_y = py + 27.0
    visible = int((ph - 30) / EH)
    entries = peg_log[-visible:] if len(peg_log) > visible else peg_log

    if not entries:
        cmds.append(CanvasText(px + PEG_PANEL_W / 2, py + ph / 2, "No pegging yet", size=9.0, color=C_MUTED, align="center_center"))
        return

    # Column x offsets (left-aligned text, panel width = 230)
    # who(6) | card/label(30) | =count(62) | +pts(92) | reason(112)
    for i, e in enumerate(entries):
        ey = list_y + i * EH
        who = e.get("who", "")
        card = e.get("card")
        pts = int(e.get("pts", 0))
        reasons = e.get("reasons", [])
        count = int(e.get("count", 0))

        if pts > 0:
            cmds.append(CanvasRect(px + 2, ey, PEG_PANEL_W - 4, EH - 1, "#1e1e32", radius=2.0))

        who_col = C_BLUE if who == "You" else C_RED
        cmds.append(CanvasText(px + 6, ey + 5, who, size=8.0, color=who_col, bold=True))

        if card:
            cmds.append(CanvasText(px + 30, ey + 5, card, size=8.0, color=C_TEXT))
            cmds.append(CanvasText(px + 62, ey + 5, f"={count}", size=7.5, color=C_MUTED))
        else:
            lbl = reasons[0] if reasons else ""
            cmds.append(CanvasText(px + 30, ey + 5, lbl, size=8.0, color=C_MUTED))

        if pts > 0:
            cmds.append(CanvasText(px + 92, ey + 5, f"+{pts}", size=9.0, color=C_GREEN, bold=True))
            rsn = ", ".join(reasons)
            cmds.append(CanvasText(px + 112, ey + 5, rsn, size=7.0, color=C_MUTED))

def _draw_crib_area(cmds, w, h, dealer, crib):
    # Position to the right of the dealer's hand area
    SLOT_OFF = 5.0
    cx = w - CARD_W - 18.0
    cy = (h - 160.0) if dealer == 0 else 90.0
    owner = "Your crib" if dealer == 0 else "CPU crib"
    cmds.append(CanvasText(cx + CARD_W / 2, cy - 14, owner, size=9.0, color=C_MUTED, align="center_center"))
    # 4 placeholder slots, slightly stacked
    for i in range(4):
        ox = cx - i * SLOT_OFF
        oy = cy + i * SLOT_OFF
        cmds.append(CanvasRect(ox - 1, oy - 1, CARD_W + 2, CARD_H + 2, C_BORDER, radius=6.0))
        cmds.append(CanvasRect(ox, oy, CARD_W, CARD_H, "#252535", radius=5.0))
    # Fill slots with face-down cards as crib fills
    for i, card in enumerate(crib[:4]):
        ox = cx - i * SLOT_OFF
        oy = cy + i * SLOT_OFF
        _draw_card(cmds, ox, oy, card, face_up=False)

def _draw_scores(cmds, w, h, player_score, cpu_score, dealer):
    pad = 14.0
    box_top = 6
    box_h = 40
    box_bottom = box_top + box_h

    cmds.append(CanvasRect(pad - 4, box_top, 130, box_h, C_SURFACE, radius=6.0))
    you_tag = " · DEALER" if dealer == 0 else ""
    cmds.append(CanvasText(pad, box_top + 7, "YOU" + you_tag, size=9.0, color=C_YELLOW if dealer == 0 else C_MUTED))
    cmds.append(CanvasText(pad, box_top + 19, str(player_score), size=16.0, color=C_BLUE, bold=True))

    rx = w - 144.0
    cmds.append(CanvasRect(rx - 4, box_top, 130, box_h, C_SURFACE, radius=6.0))
    cpu_tag = " · DEALER" if dealer == 1 else ""
    cmds.append(CanvasText(rx, box_top + 7, "CPU" + cpu_tag, size=9.0, color=C_YELLOW if dealer == 1 else C_MUTED))
    cmds.append(CanvasText(rx, box_top + 19, str(cpu_score), size=16.0, color=C_RED, bold=True))

    bar_w = w - 304.0
    bar_x = 148.0
    bar_mid = box_top + box_h / 2
    cmds.append(CanvasRect(bar_x, bar_mid - 8, bar_w, 7, C_BORDER, radius=4.0))
    p_fill = min(player_score / WIN_SCORE, 1.0) * bar_w
    c_fill = min(cpu_score / WIN_SCORE, 1.0) * bar_w
    if p_fill > 0:
        cmds.append(CanvasRect(bar_x, bar_mid - 8, p_fill, 7, C_BLUE, radius=4.0))
    cmds.append(CanvasRect(bar_x, bar_mid + 1, bar_w, 7, C_BORDER, radius=4.0))
    if c_fill > 0:
        cmds.append(CanvasRect(bar_x, bar_mid + 1, c_fill, 7, C_RED, radius=4.0))
