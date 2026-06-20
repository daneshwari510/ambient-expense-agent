import base64
import json
import logging
import os

from fastapi import FastAPI, Request
from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from expense_agent.agent import root_agent

# Configure standard Python console logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ambient_expense")

# Ensure OTEL is disabled as requested
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["OTEL_TO_CLOUD"] = "False"

# Initialize ADK App and Runner
# Use SqliteSessionService to ensure the data is written to .adk/session.db so the Dev UI can see it
agent_app = App(name="expense_agent", root_agent=root_agent)
session_service = SqliteSessionService(db_path="expense_agent/.adk/session.db")
runner = Runner(app=agent_app, session_service=session_service)

# Initialize FastAPI
app = FastAPI(title="Ambient Expense Service")

@app.post("/")
async def pubsub_trigger(request: Request):
    """Accepts Cloud Pub/Sub pushes and feeds them to the workflow."""
    payload = await request.json()
    logger.info("Received Pub/Sub message")
    
    # Extract subscription and normalize down to a short name
    subscription = payload.get("subscription", "default-sub")
    if subscription:
        # Normalize projects/my-project/subscriptions/my-sub -> my-sub
        subscription = subscription.split("/")[-1]
    
    logger.info(f"Processing event for subscription: {subscription}")
    
    # Extract message data
    message = payload.get("message", {})
    data = message.get("data", "")
    
    # Since parse_event_node can handle both direct JSON strings and base64 encoded strings
    # from a standard PubSub message envelope, we just pass the raw data string in.
    # However, InMemoryRunner expects a string input if our START node accepts a string.
    # Actually, ADK 2.0 InMemoryRunner wrapped START node accepts types.Content or dict.
    # But wait, our parse_event_node accepts a string: `def parse_event_node(node_input: str, ctx: Context)`
    # The ADK Runner wraps `new_message` automatically.
    
    # If the input is empty or invalid, our parse node will handle it gracefully
    # We will just pass the JSON payload directly so `parse_event_node` can parse it.
    
    # Let's create a session mapped to the standard "user" user ID 
    # so that it automatically appears in the Dev UI
    session = await runner.session_service.create_session(
        app_name="expense_agent", user_id="user"
    )
    
    # Prepare the input string to feed the workflow.
    # `payload` contains the whole Pub/Sub envelope {"message": {"data": "base64..."}, "subscription": "..."}
    # This exactly matches what parse_event_node expects if we serialize it to a JSON string.
    event_json_str = json.dumps(payload)
    
    try:
        # Feed the workflow!
        async for event in runner.run_async(
            user_id="user",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part.from_text(text=event_json_str)])
        ):
            # We can log events if we want, or just wait for it to complete/pause
            if event.output:
                logger.info(f"Workflow event output: {event.output}")
                
        logger.info(f"Workflow processed successfully for session: {session.id}")
        return {"status": "success", "session_id": session.id}
        
    except Exception as e:
        logger.error(f"Error running workflow: {e}", exc_info=True)
        return {"status": "error", "error": str(e)}

@app.get("/health")
async def health_check():
    return {"status": "ok"}
