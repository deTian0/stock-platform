"""策略档位（tracks）— 双档方案的唯一真源（ADR 0100）。

**档 = 权重 × 评分闸门 × 退出规则**。生产只认档，不认散落各处的开关：

* ``baseline`` 基线档 — 出厂 lvrev：``W_DEFAULT``（vol .5 / rev .5）+ ``ExitPolicy()``。
  不传档即此档，输出与改动前逐位一致。
* ``attack``   进攻档 — 出厂权重 + ``trail_tp``（峰值收益 ≥ +8% 后自峰值回吐 ≥ 5%
  即离场，不受 ``min_hold`` 限制）。ADR 0094 唯一通过四条的变体。
* ``defense``  防守档 — ``W_S2``（vol .4 / rev .3 / 动量 .3）+ 出厂退出。
  动量列缺失时该因子退化为常数 0.5，权重仍在但无效 ⇒ 调用方须先
  :func:`ensure_momentum`（或让 ``panel`` 带 ``momentum``）。

档位不是新策略：权重取自 :data:`lvrev.W_DEFAULT` / :data:`lvrev.W_S2`，退出规则取自
:class:`rules.ExitPolicy`。这里只做「组合 + 命名 + 证据」，方便配置化切换与复现。

证据（2021-01-04 ~ 2026-11-30，共享 ``book_replay``，初始 5 万，``max_positions=15``，
``max_picks_per_day=8``，``min_pick_score=0.80``）见各档 ``evidence`` 字段。

SIMULATE only；``liveTradingEnabled=False``；非投资建议。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .lvrev import W_DEFAULT, W_S2
from .rules import ExitPolicy

#: 不传档时的出厂档；生产默认，逐位兼容。
DEFAULT_TRACK = "baseline"

#: 证据区间与口径（写入 payload，避免数字脱离上下文）。
EVIDENCE_SPAN = "2021-01-04~2026-11-30"
EVIDENCE_SOURCE = "book_replay 共享日循环；初始 5 万；max_positions=15；max_picks_per_day=8；min_pick_score=0.80"


def _weights(base: Mapping[str, float]) -> dict[str, float]:
    return {str(k): float(v) for k, v in dict(base).items()}


@dataclass(frozen=True)
class TrackSpec:
    """一个档位：权重 + 退出规则 + 评分闸门 + 可复现的证据。

    ``exit`` 只存 ``ExitPolicy`` 的**非默认**开关（空 = 出厂退出），
    ``policy()`` 每次构造新实例，调用方拿到的是副本，改不动注册表。
    """

    id: str
    label: str
    weights: Mapping[str, float]
    exit: Mapping[str, Any] = field(default_factory=dict)
    min_pick_score: float = 0.80
    #: 复现该档用的 ``lvrev_enhancement`` 变体 id（只决定退出链，权重单独传）。
    variant: str = "baseline"
    summary: str = ""
    evidence: Mapping[str, Any] = field(default_factory=dict)
    aliases: tuple[str, ...] = ()

    def policy(self) -> ExitPolicy:
        """新构造的 ``ExitPolicy``；注册表里的实例永不被共享或修改。"""
        return ExitPolicy(**{str(k): v for k, v in dict(self.exit).items()})

    def weights_dict(self) -> dict[str, float]:
        return _weights(self.weights)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "weights": self.weights_dict(),
            "exit": dict(self.exit),
            "minPickScore": float(self.min_pick_score),
            "variant": self.variant,
            "summary": self.summary,
            "evidence": dict(self.evidence),
            "aliases": list(self.aliases),
            "isDefault": self.id == DEFAULT_TRACK,
        }


_TRACK_SPECS: tuple[TrackSpec, ...] = (
    TrackSpec(
        id="baseline",
        label="基线档",
        weights=_weights(W_DEFAULT),
        exit={},
        min_pick_score=0.80,
        variant="baseline",
        summary="出厂 lvrev：低波 50% + 反转 50%，出厂退出（-8% 硬止损 / 6% 移动止损 / 最短持有 45 日）。",
        evidence={
            "span": EVIDENCE_SPAN,
            "totalReturn": 0.4299,
            "maxDrawdown": -0.2088,
            "sharpe": 0.5181,
            "winRate": 0.4401,
            "nTrades": 568,
            "avgHoldDays": 34.61,
            "turnoverPerYear": 100.0,
        },
    ),
    TrackSpec(
        id="attack",
        label="进攻档",
        weights=_weights(W_DEFAULT),
        exit={"trail_tp": True},
        min_pick_score=0.80,
        variant="trail_tp",
        summary="出厂权重 + 移动止盈：峰值 ≥ +8% 后回吐 ≥5% 离场（不受最短持有约束）。",
        evidence={
            "span": EVIDENCE_SPAN,
            "totalReturn": 0.6937,
            "maxDrawdown": -0.1924,
            "sharpe": 0.7353,
            "winRate": 0.5192,
            "nTrades": 676,
            "avgHoldDays": 28.8,
            "turnoverPerYear": 119.0,
        },
        aliases=("trail_tp", "trail-tp", "aggressive"),
    ),
    TrackSpec(
        id="defense",
        label="防守档",
        weights=_weights(W_S2),
        exit={},
        min_pick_score=0.80,
        variant="baseline",
        summary="低波 40% + 反转 30% + 动量 30%，出厂退出；靠「少而准」压回撤与换手。",
        evidence={
            "span": EVIDENCE_SPAN,
            "totalReturn": 0.4296,
            "maxDrawdown": -0.1188,
            "sharpe": 0.7397,
            "winRate": 0.4767,
            "nTrades": 300,
            "avgHoldDays": 39.1,
            "turnoverPerYear": 52.8,
        },
        aliases=("mom30", "mom-30", "defensive"),
    ),
)

#: ``id → TrackSpec``（按登记顺序）。
TRACKS: dict[str, TrackSpec] = {spec.id: spec for spec in _TRACK_SPECS}

#: 档位 id 列表（登记顺序，``baseline`` 在首）。
TRACK_IDS: tuple[str, ...] = tuple(spec.id for spec in _TRACK_SPECS)


def resolve_track_id(track: str | None) -> str:
    """把 id / 别名 / 中文标签解析成规范 id；``None`` → 出厂档。

    未知名字抛 ``ValueError`` —— 静默回落到基线会让「跑错档」看起来像正常输出。
    """
    raw = str(track or "").strip()
    if not raw:
        return DEFAULT_TRACK
    low = raw.lower()
    if low in TRACKS:
        return low
    for spec in _TRACK_SPECS:
        if low in {a.lower() for a in spec.aliases} or raw == spec.label:
            return spec.id
    raise ValueError(f"unknown track: {track!r}；可选 {list(TRACK_IDS)}（别名亦可）")


def get_track(track: str | None = None) -> TrackSpec:
    """按 id / 别名取档位；``None`` / 空串 → :data:`DEFAULT_TRACK`。"""
    return TRACKS[resolve_track_id(track)]


def list_tracks() -> list[dict[str, Any]]:
    """档位清单（JSON 友好），供 CLI / HTTP / 文档引用。"""
    return [spec.to_dict() for spec in _TRACK_SPECS]


def ensure_momentum(frame: Any) -> Any:
    """给特征帧补 ``momentum`` 列（10 日复权收益），已有则原样返回。

    ``lvrev.factor_scores`` 读的就是这个列名；缺列时动量因子恒为 0.5，
    防守档的 0.3 权重会退化成「白扣分」。非破坏性：返回的是同一对象或副本，
    调用方手里的帧不会被就地改写。
    """
    if frame is None or getattr(frame, "empty", True):
        return frame
    if "momentum" in frame.columns:
        return frame
    out = frame.copy()
    out["momentum"] = out.groupby("code", sort=False)["close"].pct_change(10)
    return out


def run_track(
    feats: Any,
    *,
    track: str | None = None,
    params: Any = None,
    name_map: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """用共享 ``book_replay`` 回放一个档位，返回带 ``track`` 标记的 payload。

    与 :func:`lvrev_enhancement.run_lvrev_variant` 同一引擎：变体决定退出链，
    ``weights`` 决定打分，两者都来自注册表 ⇒ 不会出现「跑了别的档」的漂移。
    """
    from .lvrev_enhancement import run_lvrev_variant

    spec = get_track(track)
    res = run_lvrev_variant(
        feats,
        variant=spec.variant,
        params=params,
        name_map=name_map,
        weights=spec.weights_dict(),
    )
    res["track"] = spec.id
    res["trackLabel"] = spec.label
    res["trackWeights"] = spec.weights_dict()
    res["trackExit"] = dict(spec.exit) or {"factory": True}
    return res


__all__ = [
    "DEFAULT_TRACK",
    "EVIDENCE_SOURCE",
    "EVIDENCE_SPAN",
    "TRACKS",
    "TRACK_IDS",
    "TrackSpec",
    "ensure_momentum",
    "get_track",
    "list_tracks",
    "resolve_track_id",
    "run_track",
]
