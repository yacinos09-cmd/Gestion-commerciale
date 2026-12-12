"""Modèles de validation des données entrantes (Pydantic)."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

Role = Annotated[str, Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_-]+$")]  # code d'un profil (table profiles)
Code = Field(min_length=1, max_length=20, pattern=r"^[A-Z0-9_]+$")  # code d'une liste de référence
Stage = Literal["BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET"]
Permission = Literal["clients", "productions", "diffusion", "prospection", "courrier", "evenements", "reunions"]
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
    job_title_id: Optional[int] = None
    permissions: Optional[list[Permission]] = None  # None : droits par défaut du rôle


class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    permissions: list[Permission] = []
    apply_to_users: bool = False  # modification : appliquer aussi ces droits aux utilisateurs du profil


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
    lang: str = Code
    required: bool = False
    recorded: bool = False


class VoicesIn(BaseModel):
    items: list[VoiceIn]


class ProductionIn(BaseModel):
    client_id: int
    campaign_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=200)
    media: str = Code
    format: str = Field(default="", max_length=120)
    reference: str = Field(default="", max_length=60)
    duration_sec: int = Field(default=30, ge=1, le=3600)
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


class DiffusionIn(BaseModel):
    """Programmation à l'antenne d'une production : période, jours et écrans."""
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    active_days: str = Field(default="1111111", pattern=r"^[01]{7}$")
    diffusion_notes: str = Field(default="", max_length=2000)
    placements: list[PlacementIn] = []
    # Répétition : '' = tous les jours de la période ; MENSUEL = chaque mois du jour recur_from au jour recur_to ;
    # EVENEMENT = seulement pendant les occurrences de l'événement annuel recur_event_id (Ramadan, fête nationale…)
    recur_kind: Literal["", "MENSUEL", "EVENEMENT"] = ""
    recur_from: Optional[int] = Field(default=None, ge=1, le=31)
    recur_to: Optional[int] = Field(default=None, ge=1, le=31)
    recur_event_id: Optional[int] = None

    @model_validator(mode="after")
    def check_dates(self) -> "DiffusionIn":
        if bool(self.start_date) != bool(self.end_date):
            raise ValueError("Indiquez la date de début ET la date de fin de diffusion (ou aucune des deux)")
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Période invalide : la date de fin de diffusion précède la date de début")
        if self.placements and not self.start_date:
            raise ValueError("Indiquez la période de diffusion avant de choisir les écrans")
        ids = [p.slot_id for p in self.placements]
        if len(ids) != len(set(ids)):
            raise ValueError("Un même créneau est programmé deux fois pour cette production")
        if self.recur_kind == "MENSUEL" and (not self.recur_from or not self.recur_to):
            raise ValueError("Diffusion mensuelle : indiquez le premier et le dernier jour du mois (ex. du 15 au 20)")
        if self.recur_kind == "EVENEMENT" and not self.recur_event_id:
            raise ValueError("Choisissez l'événement annuel pendant lequel la production doit passer")
        if self.recur_kind != "MENSUEL":
            self.recur_from = self.recur_to = None
        if self.recur_kind != "EVENEMENT":
            self.recur_event_id = None
        return self


class SlotIn(BaseModel):
    media: str = Code
    category: str = Code
    name: str = Field(min_length=1, max_length=120)
    start_time: str = Field(default="", pattern=r"^(\d{2}:\d{2})?$")
    end_time: str = Field(default="", pattern=r"^(\d{2}:\d{2})?$")
    capacity_sec: int = Field(default=180, ge=0, le=7200)
    active: bool = True
    sort_order: int = 0


class RefItemIn(BaseModel):
    """Élément d'une liste de référence (support, catégorie d'écran, format, langue, intitulé de poste)."""
    code: Optional[str] = Field(default=None, max_length=20, pattern=r"^[A-Za-z0-9_]*$")
    name: str = Field(min_length=1, max_length=120)
    parent: str = Field(default="", max_length=20)
    duration_sec: Optional[int] = Field(default=None, ge=1, le=3600)
    color: str = Field(default="", pattern=r"^(#[0-9a-fA-F]{6})?$")
    sort_order: int = 0
    active: bool = True


class EventIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["FIXE", "HIJRI"] = "FIXE"
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)
    duration_days: int = Field(default=1, ge=1, le=60)
    notice_days: int = Field(default=60, ge=0, le=180)
    color: str = Field(default="#0d9488", pattern=r"^#[0-9a-fA-F]{6}$")
    active: bool = True
    notes: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def check_day(self) -> "EventIn":
        limit = 30 if self.kind == "HIJRI" else [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][self.month - 1]
        if self.day > limit:
            raise ValueError(f"Jour invalide pour ce mois (maximum {limit})")
        return self


class EventOverrideIn(BaseModel):
    occ_year: int = Field(ge=1300, le=2200)
    start_date: Optional[date] = None  # vide : revenir à la date calculée
    note: str = Field(default="", max_length=300)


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
    production_id: Optional[int] = None

    @model_validator(mode="after")
    def check_text(self) -> "MailIn":
        if self.source_type == "TEXTE" and not self.text_content.strip():
            raise ValueError("Collez le texte du courrier (ou choisissez « Scanner »)")
        return self


class MailStageIn(BaseModel):
    stage: MailStage
    comment: str = Field(default="", max_length=1000)
