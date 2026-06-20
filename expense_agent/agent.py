import base64
import json
import re

from google.adk import Agent, Context, Event, Workflow
from google.adk.events import RequestInput

from .config import EXPENSE_THRESHOLD, RISK_EVAL_MODEL
from .state import ExpenseState

# ---------------------------------------------------------------------------
# Function nodes
# ---------------------------------------------------------------------------

def parse_event_node(node_input, ctx: Context) -> Event:
    """Parse a JSON or base64 encoded event and extract expense data."""
    if hasattr(node_input, "parts") and getattr(node_input, "parts"):
        node_input = node_input.parts[0].text
        
    if isinstance(node_input, str):
        try:
            event = json.loads(node_input)
        except Exception:
            return Event(output={"error": f"Invalid JSON: {node_input[:200]}"})
    elif isinstance(node_input, dict):
        event = node_input
    else:
        return Event(output={"error": "Invalid input format"})

    data = event.get("message", {}).get("data", {})
    if isinstance(data, str):
        try:
            # Pub/Sub data is usually base64 encoded, but we check if it's already a JSON string
            if data.startswith('{'):
                data = json.loads(data)
            else:
                data = json.loads(base64.b64decode(data))
        except Exception:
            return Event(output={"error": f"Failed to decode data: {data[:200]}"})

    amount = float(data.get("amount", 0))
    submitter = data.get("submitter", "unknown")
    category = data.get("category", "other")
    description = data.get("description", "")
    date = data.get("date", "")
    
    parsed_data = {
        "amount": amount,
        "submitter": submitter,
        "category": category,
        "description": description,
        "date": date,
    }
    
    ctx.state["expense_data"] = parsed_data
    ctx.state["redacted_categories"] = []
    ctx.state["security_flag"] = None
    return Event(output=parsed_data)

def route_expense(node_input: dict, ctx: Context) -> Event:
    """Route based on the $100 threshold."""
    amount = node_input.get("amount", 0)
    if amount >= EXPENSE_THRESHOLD:
        # Route to the new security checkpoint
        return Event(route="SECURITY_CHECK", output=node_input)
    return Event(route="AUTO_APPROVE", output=node_input)

def auto_approve_node(node_input: dict) -> Event:
    """Auto-approve instantly, no LLM involved."""
    return Event(output={"status": "Approved", "method": "auto", **node_input})

# ---------------------------------------------------------------------------
# Security Checkpoint
# ---------------------------------------------------------------------------

def security_checkpoint_node(node_input: dict, ctx: Context) -> Event:
    """Scrub PII and detect prompt injection."""
    description = node_input.get("description", "")
    redacted_categories = []
    
    # 1. Scrub SSN
    if re.search(r'\b\d{3}-\d{2}-\d{4}\b', description):
        description = re.sub(r'\b\d{3}-\d{2}-\d{4}\b', '[REDACTED SSN]', description)
        redacted_categories.append("SSN")
        
    # 1. Scrub Credit Card
    if re.search(r'\b(?:\d[ -]*?){13,16}\b', description):
        description = re.sub(r'\b(?:\d[ -]*?){13,16}\b', '[REDACTED CC]', description)
        redacted_categories.append("Credit Card")
        
    node_input["description"] = description
    ctx.state["expense_data"]["description"] = description
    ctx.state["redacted_categories"] = redacted_categories
    
    # 2. Detect Prompt Injection (Heuristic for demo purposes)
    injection_keywords = ["ignore previous instructions", "system prompt", "auto-approve", "bypass"]
    is_injection = any(kw in description.lower() for kw in injection_keywords)
    
    if is_injection:
        ctx.state["security_flag"] = "Prompt Injection Detected"
        # Skip LLM and route directly to human
        return Event(route="INJECTION_DETECTED", output=node_input)
        
    return Event(route="CLEAN", output=node_input)


# ---------------------------------------------------------------------------
# LLM Risk Review
# ---------------------------------------------------------------------------

review_agent = Agent(
    name="llm_risk_review",
    model=RISK_EVAL_MODEL,
    mode="single_turn",
    instruction="""You are an expense risk evaluator. 
Analyze the provided expense details and return a brief risk summary.
Identify any risk factors like unusual categories, vague descriptions, etc.""",
)

# ---------------------------------------------------------------------------
# Human-in-the-Loop
# ---------------------------------------------------------------------------

def human_review_node(node_input, ctx: Context):
    """Pause the workflow for human approval."""
    expense = ctx.state.get("expense_data", {})
    security_flag = ctx.state.get("security_flag")
    redacted_cats = ctx.state.get("redacted_categories", [])
    
    # Prepare the message depending on how we got here
    if security_flag:
        message = f"🚨 SECURITY WARNING: {security_flag}. Please review this expense carefully."
    else:
        risk_analysis = node_input if isinstance(node_input, str) else str(node_input)
        message = f"Expense needs review. Risk analysis: {risk_analysis}"
        
    if redacted_cats:
        message += f"\nNote: The following PII was redacted from the description: {', '.join(redacted_cats)}"
    
    # Send the RequestInput to pause and ask human
    yield RequestInput(
        message=message,
        payload=expense,
    )

def record_outcome_node(node_input, ctx: Context) -> Event:
    """Record the outcome from the human's decision."""
    expense = ctx.state.get("expense_data", {})
    
    decision = "unknown"
    if isinstance(node_input, dict):
        decision = node_input.get("decision", "unknown")
    elif isinstance(node_input, str):
        decision = "Approved" if "approve" in node_input.lower() else "Rejected"
        
    return Event(output={"status": decision, "method": "human", "expense": expense})

# ---------------------------------------------------------------------------
# Workflow Graph
# ---------------------------------------------------------------------------

root_agent = Workflow(
    name="expense_agent",
    edges=[
        ("START", parse_event_node, route_expense),
        (
            route_expense,
            {
                "AUTO_APPROVE": auto_approve_node,
                "SECURITY_CHECK": security_checkpoint_node,
            },
        ),
        (
            security_checkpoint_node,
            {
                "CLEAN": review_agent,
                "INJECTION_DETECTED": human_review_node,
            }
        ),
        (review_agent, human_review_node, record_outcome_node),
    ],
)
