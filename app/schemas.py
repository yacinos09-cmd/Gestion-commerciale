"""Modèles de validation des données entrantes (Pydantic)."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

Role = Literal["admin", "commercial", "production", "lecture"]
Media = Literal["TV", "RADIO"]
Stage = Literal["BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET"]
SpotStatus = Literal["EN_PRODUCTION", "VALIDE", "EN_COURS", "TERMINE"]
SlotCategory = Literal["AVANT_JT", "APRES_JT", "PROGRAMME", "RADIO"]
Lang = Literal["AF", "FR", "AR", "SO", "EN"]
VisitStatus = Literal["PREVUE", "REALISEE", "ANNULEE"]
VisitResult = Literal["BON", "PROMESSE", "MAUVAIS"]
MailStage = Literal["RECU", "ATTRIBUE", "EN_COURS", "ATTENTE", "TRAITE"]
Priority = Literal["NORMALE", "URGENTE"]
HexColor = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6, max_length=200)


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=60, pattern=r"^[A-Za-z0-9._-]+$")
    full_name: str = Field(default="", max_length=120)
    role: Role
    active: bool = True
    password: Optional[str] = Field(default=None, min_length=6, max_length=200)
    color: Optional[str] = HexColor


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    contact_name: str = ""
    email: str = ""
    phone: str = ""
    sector: str = ""
    address: str = ""
    notes: str = ""


class CampaignIn(BaseModel):
    client_id: int
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    budget: Optional[float] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_dates(self) -> "CampaignIn":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("La date de fin de campagne précède la date de début")
        return self


class VoiceIn(BaseModel):
    lang: Lang
    required: bool = False
    recorded: bool = False


class VoicesIn(BaseModel):
    items: list[VoiceIn]


class ProductionIn(BaseModel):
    client_id: int
    campaign_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=200)
    media: Media
    format: str = ""
    responsible: str = ""
    deadline: Optional[date] = None
    stage: Stage = "BRIEF"
    brief: str = ""
    deliverables: str = ""
    notes: str = ""
    voiceovers: Optional[list[VoiceIn]] = None


class StageIn(BaseModel):
    stage: Stage
    comment: str = Field(default="", max_length=500)


class PlacementIn(BaseModel):
    slot_id: int
    passages_per_day: int = Field(default=1, ge=1, le=50)


class SpotIn(BaseModel):
    campaign_id: int
    production_id: Optional[int] = None
    media: Media
    reference: str = Field(default="", max_length=60)
    title: str = Field(min_length=1, max_length=200)
    duration_sec: int = Field(default=30, ge=1, le=600)
    status: SpotStatus = "EN_PRODUCTION"
    start_date: date
    end_date: date
    active_days: str = Field(default="1111111", pattern=r"^[01]{7}$")
    notes: str = ""
    placements: list[PlacementIn] = []

    @model_validator(mode="after")
    def check_dates(self) -> "SpotIn":
        if self.end_date < self.start_date:
            raise ValueError("Période invalide : la date de fin de diffusion précède la date de début")
        ids = [p.slot_id for p in self.placements]
        if len(ids) != len(set(ids)):
            raise ValueError("Un même créneau est programmé deux fois pour ce spot")
        return self


class SlotIn(BaseModel):
    media: Media
    category: SlotCategory
    name: str = Field(min_length=1, max_length=120)
    start_time: str = Field(default="", pattern=r"^(\d{2}:\d{2})?$")
    end_time: str = Field(default="", pattern=r"^(\d{2}:\d{2})?$")
    capacity_sec: int = Field(default=180, ge=0, le=7200)
    active: bool = True
    sort_order: int = 0

    @field_validator("category")
    @classmethod
    def radio_category(cls, v: str, info) -> str:  # type: ignore[no-untyped-def]
        media = info.data.get("media")
        if media == "RADIO" and v != "RADIO":
            raise ValueError("Un créneau radio doit avoir la catégorie « Écran radio »")
        if media == "TV" and v == "RADIO":
            raise ValueError("Un créneau TV doit être Avant JT, Après JT ou Dans les programmes")
        return v


class SettingsIn(BaseModel):
    station_name: str = Field(min_length=1, max_length=120)
    alert_days_warning: int = Field(ge=1, le=90)
    alert_days_critical: int = Field(ge=0, le=60)
    production_alert_days: int = Field(ge=0, le=60)


class VisitIn(BaseModel):
    user_id: Optional[int] = None  # commercial ; par défaut l'utilisateur connecté
    client_id: Optional[int] = None
    prospect_name: str = Field(default="", max_length=200)
    contact_name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=60)
    visit_date: date
    visit_time: str = Field(default="", pattern=r"^(\d{2}:\d{2})?$")
    location: str = Field(default="", max_length=200)
    objective: str = Field(default="", max_length=2000)
    status: VisitStatus = "PREVUE"

    @model_validator(mode="after")
    def check_target(self) -> "VisitIn":
        if not self.client_id and not self.prospect_name.strip():
            raise ValueError("Choisissez un client existant ou saisissez le nom du prospect")
        return self


class VisitReportIn(BaseModel):
    result: VisitResult
    summary: str = Field(min_length=3, max_length=5000)
    next_step: str = Field(default="", max_length=1000)
    follow_up_date: Optional[date] = None


class MailIn(BaseModel):
    received_date: date
    sender: str = Field(default="", max_length=200)
    client_id: Optional[int] = None
    subject: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=5000)
    notes: str = Field(default="", max_length=5000)
    source_type: Literal["SCAN", "TEXTE"] = "SCAN"
    text_content: str = Field(default="", max_length=200_000)
    priority: Priority = "NORMALE"
    assignee_id: Optional[int] = None
    due_date: Optional[date] = None
    campaign_id: Optional[int] = None
    spot_id: Optional[int] = None

    @model_validator(mode="after")
    def check_text(self) -> "MailIn":
        if self.source_type == "TEXTE" and not self.text_content.strip():
            raise ValueError("Collez le texte du courrier (ou choisissez « Scanner »)")
        return self


class MailStageIn(BaseModel):
    stage: MailStage
    comment: str = Field(default="", max_length=1000)
