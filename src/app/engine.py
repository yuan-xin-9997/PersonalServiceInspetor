"""Compatibility facade for the inspection engine and layer metadata."""

from .domain.layers import CATEGORY_LABELS, CATEGORY_ORDER
from .services.engine import InspectionEngine, NotificationSink

__all__ = ["CATEGORY_LABELS", "CATEGORY_ORDER", "InspectionEngine", "NotificationSink"]
