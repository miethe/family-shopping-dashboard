"""Database models for the Family Gifting Dashboard API."""

from app.models.activity import ActivityLog
from app.models.apple_challenge import AppleChallenge
from app.models.auth_session import AuthSession
from app.models.base import BaseModel, TimestampMixin
from app.models.brand import Brand
from app.models.comment import Comment, CommentParentType
from app.models.entity_budget import EntityBudget
from app.models.field_option import FieldOption
from app.models.gift import Gift, GiftPriority
from app.models.gift_person import GiftPerson, GiftPersonRole
from app.models.gift_reveal import GiftReveal, GiftRevealKeep, LegacyRevealReview
from app.models.gifting_action import GiftingActionReceipt
from app.models.gifting_agent import GiftingAgentPairing
from app.models.group import Group, PersonGroup
from app.models.holiday import Holiday
from app.models.list import List, ListType, ListVisibility
from app.models.list_item import ListItem, ListItemStatus
from app.models.media_upload import MediaUpload
from app.models.occasion import Occasion, OccasionType
from app.models.pending_apple_link import PendingAppleLink
from app.models.person import Person, PersonOccasion
from app.models.person_binding import PersonBinding
from app.models.store import GiftStore, Store
from app.models.tag import Tag, gift_tags
from app.models.user import User

__all__ = [
    # Base
    "BaseModel",
    "ActivityLog",
    "AppleChallenge",
    "PendingAppleLink",
    "TimestampMixin",
    # Core entities
    "User",
    "Person",
    "PersonBinding",
    "GiftReveal",
    "GiftRevealKeep",
    "LegacyRevealReview",
    "GiftingActionReceipt",
    "GiftingAgentPairing",
    "MediaUpload",
    "Occasion",
    "List",
    "Gift",
    "Store",
    "Brand",
    "Group",
    # Junction/dependent entities
    "ListItem",
    "Tag",
    "Comment",
    "EntityBudget",
    "FieldOption",
    "PersonOccasion",
    "GiftPerson",
    "GiftPersonRole",
    "PersonGroup",
    # Association tables
    "gift_tags",
    "GiftStore",
    # Enums
    "OccasionType",
    "ListType",
    "ListVisibility",
    "ListItemStatus",
    "CommentParentType",
    "GiftPriority",
]

from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
