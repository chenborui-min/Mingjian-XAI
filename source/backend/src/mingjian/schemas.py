from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)


class CaseRequest(StrictModel):
    dataset_id: str
    title: str = Field(min_length=1, max_length=160)
    values: dict
    source_row: int | None = None
    parent_id: str | None = None


class PredictRequest(StrictModel):
    case_id: str
    model_id: str | None = None


class ExplainRequest(StrictModel):
    prediction_id: str
    mode: Literal["standard", "deep"] = "standard"
    seed: int = Field(default=17, ge=0, le=2**31 - 1)
    refresh: bool = False


class CounterfactualRequest(StrictModel):
    variant: Literal["legacy","v2","bounds","compare"] = "legacy"
    risk: float = Field(default=.1,ge=.08,le=.4)
    prediction_id: str
    mode: Literal["historical", "action"] = "historical"
    locked: list[str] = Field(default_factory=list, max_length=100)
    permitted_ranges: dict[str, tuple[float, float]] = Field(default_factory=dict)
    max_changes: int = Field(default=3, ge=1, le=10)
    count: int = Field(default=3, ge=1, le=5)
    budget: int = Field(default=6000, ge=300, le=50000)
    seconds: int = Field(default=20, ge=2, le=120)
    margin: float = Field(default=0.03, ge=0, le=0.3)
    seed: int = Field(default=17, ge=0, le=2**31 - 1)
    robust: bool = True
    support: bool = True
    method: Literal["beam", "nearest", "dice_random", "dice_genetic"] = "beam"


class TrainingRequest(StrictModel):
    dataset_id: str
    families: list[Literal["logistic", "tree", "ebm", "xgboost", "tabnet", "ft_transformer"]] = Field(
        min_length=1, max_length=6
    )
    seeds: list[int] = Field(default_factory=lambda: [17], min_length=1, max_length=10)
    profile: Literal["development", "research"] = "development"


class ReviewRequest(StrictModel):
    prediction_id: str
    decision: Literal["reviewed", "needs_information", "archived"]
    comment: str = Field(min_length=2, max_length=4000)
    expected_revision: int = Field(ge=1)


class ExperimentRequest(StrictModel):
    model_id: str
    suite: Literal["review", "counterfactual", "attention", "explanation", "final_evaluation"]
    profile: Literal["development", "research"] = "development"
    limit: int = Field(default=12, ge=1, le=10000)
    seed: int = Field(default=17, ge=0, le=2**31 - 1)
    confirm_protocol: bool = False
    study_id: str | None = Field(default=None, max_length=80)
    budget_regime: Literal["equal_calls", "equal_time"] = "equal_calls"
