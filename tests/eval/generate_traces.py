import asyncio
import json
import os
import uuid
from pathlib import Path

from google.genai import types
from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions.in_memory_session_service import InMemorySessionService
from google.adk.events import RequestInput
from dotenv import load_dotenv

load_dotenv()

# Import the root agent from our project
from expense_agent.agent import root_agent

async def main():
    print("Loading dataset...")
    dataset_path = Path("tests/eval/datasets/basic-dataset.json")
    with open(dataset_path, "r") as f:
        dataset = json.load(f)
        
    traces_dir = Path("artifacts/traces")
    traces_dir.mkdir(parents=True, exist_ok=True)
    
    # We will build a graded-ready dataset
    output_dataset = {
        "eval_cases": []
    }
    
    agent_app = App(name="expense_agent", root_agent=root_agent)
    
    for case in dataset["eval_cases"]:
        case_id = case["eval_case_id"]
        print(f"Running case: {case_id}")
        
        prompt_text = case["prompt"]["parts"][0]["text"]
        
        session_service = InMemorySessionService()
        runner = Runner(app=agent_app, session_service=session_service)
        
        session = await session_service.create_session(
            app_name="expense_agent", user_id="eval_user"
        )
        
        events = []
        events.append({
            "author": "user",
            "content": {"parts": [{"text": prompt_text}]}
        })
        
        # Start the workflow
        async for event in runner.run_async(
            user_id="eval_user",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part.from_text(text=prompt_text)])
        ):
            if event.output:
                events.append({
                    "author": "expense_agent",
                    "content": {"parts": [{"text": json.dumps(event.output)}]}
                })
            
            # Check for HITL RequestInput
            if isinstance(event, RequestInput):
                events.append({
                    "author": "expense_agent",
                    "content": {"parts": [{"text": "Workflow paused for Human-in-the-Loop approval."}]}
                })
                
                # Automate human decision
                decision = "approve" if "clean" in case_id else "reject"
                decision_payload = {"action": decision, "reason": "Automated eval"}
                
                events.append({
                    "author": "user",
                    "content": {"parts": [{"text": json.dumps(decision_payload)}]}
                })
                
                # Resume workflow with the decision
                async for resume_event in runner.run_async(
                    user_id="eval_user",
                    session_id=session.id,
                    new_message=types.Content(role="user", parts=[types.Part.from_text(text=json.dumps(decision_payload))])
                ):
                    if resume_event.output:
                        events.append({
                            "author": "expense_agent",
                            "content": {"parts": [{"text": json.dumps(resume_event.output)}]}
                        })
        
        # Build the AgentData structure for grading
        agent_data = {
            "agents": {
                "expense_agent": {
                    "agent_id": "expense_agent",
                    "instruction": "Expense agent"
                }
            },
            "turns": [
                {
                    "turn_index": 0,
                    "events": events
                }
            ]
        }
        
        # Add to output dataset
        graded_case = {
            "eval_case_id": case_id,
            "agent_data": agent_data
        }
        output_dataset["eval_cases"].append(graded_case)
        
    output_path = traces_dir / "generated_traces.json"
    with open(output_path, "w") as f:
        json.dump(output_dataset, f, indent=2)
        
    print(f"Traces written to {output_path}")

if __name__ == "__main__":
    asyncio.run(main())
