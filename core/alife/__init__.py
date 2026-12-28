"""
core/alife — CPU-only, Creatures-inspired Artificial Life Nervous System
=========================================================================
Public package API for AlphaVision-Bridge integration.
Zero GPU VRAM footprint; pure Python stdlib (< 2 ms/tick).
"""

from core.alife.biochemistry import BiochemistryEngine, BiochemistryState
from core.alife.circadian import CircadianEngine, CircadianOutput, CircadianState
from core.alife.genome import ChemicalGene, CircadianGenes, Genome, NeuralGenes, RewardGenes
from core.alife.goals import GoalEngine, GoalOutput
from core.alife.memory import EpisodicMemoryStore, EpisodicTrace
from core.alife.neural_net import (
    ACTION_EXPRESS,
    ACTION_REST,
    ACTION_SEEK,
    ACTION_SILENT,
    ACTION_SPEAK,
    MultiLobeNeuralNet,
    NeuralDecision,
)
from core.alife.orchestrator import ALifeOrchestrator, TickResult, VocalCortexPacket, parse_alife_tags
from core.alife.perception import (
    APP_CATEGORIES,
    PerceptionTransducer,
    SENSORY_CHANNELS,
    SensoryVector,
    TelemetryEvent,
    USER_TONES,
    infer_app_category,
)
from core.alife.persistence import ALifePersistence
from core.alife.reward_detector import ImplicitRewardDetector, PendingUtterance, RewardSignal

__all__ = [
    "ALifeOrchestrator",
    "ALifePersistence",
    "BiochemistryEngine",
    "BiochemistryState",
    "CircadianEngine",
    "CircadianOutput",
    "CircadianState",
    "ChemicalGene",
    "CircadianGenes",
    "Genome",
    "GoalEngine",
    "GoalOutput",
    "EpisodicMemoryStore",
    "EpisodicTrace",
    "ImplicitRewardDetector",
    "MultiLobeNeuralNet",
    "NeuralDecision",
    "NeuralGenes",
    "PendingUtterance",
    "PerceptionTransducer",
    "RewardGenes",
    "RewardSignal",
    "SENSORY_CHANNELS",
    "APP_CATEGORIES",
    "USER_TONES",
    "infer_app_category",
    "SensoryVector",
    "TelemetryEvent",
    "TickResult",
    "VocalCortexPacket",
    "parse_alife_tags",
    "ACTION_SILENT",
    "ACTION_SPEAK",
    "ACTION_EXPRESS",
    "ACTION_REST",
    "ACTION_SEEK",
]
