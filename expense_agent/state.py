from typing import Any, Dict, Optional
from pydantic import BaseModel, Field

class ExpenseState(BaseModel):
    # The raw event payload
    raw_event: Dict[str, Any] = Field(default_factory=dict)
    
    # Parsed fields
    amount: float = 0.0
    submitter: str = ""
    category: str = ""
    description: str = ""
    date: str = ""
    
    # Workflow outputs
    risk_analysis: Optional[str] = None
    outcome: Optional[str] = None
    
    # Security tracking
    redacted_categories: list[str] = Field(default_factory=list)
    security_flag: Optional[str] = None
