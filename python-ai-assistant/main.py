"""
This is the main file for the AI assistant.
It is a FastAPI application that listens for messages from the client and responds to them.
"""

import os
import json
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from getstream import AsyncStream
from getstream.models import ChannelMemberRequest, UserRequest
from getstream.webhook import verify_webhook_signature
from dotenv import load_dotenv
from model import StartAgentRequest, StopAgentRequest, NewMessageRequest
from helpers import clean_channel_id, create_bot_id

from openai_agent import OpenAIAgent

load_dotenv()

api_key = os.getenv("STREAM_API_KEY")
api_secret = os.getenv("STREAM_API_SECRET")


app = FastAPI()

# Add CORS
origins = [
    "*",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


agents = {}


@app.get("/")
async def root():
    """
    This is the root endpoint for the AI assistant.
    It returns a message indicating that the server is running.
    """
    return {
        "message": "GetStream AI Server is running",
        "apiKey": api_key,
        "activeAgents": len(agents),
    }


@app.post("/start-ai-agent")
async def start_ai_agent(request: StartAgentRequest, response: Response):
    """
    This endpoint starts an AI agent for a given channel.
    It creates a bot user and adds it to the channel.
    It also creates an agent and adds it to the agents dictionary.
    """
    server_client = AsyncStream(api_key=api_key, api_secret=api_secret)

    # Clean up channel id to remove the channel type - if necessary
    channel_id_updated = clean_channel_id(request.channel_id)

    # Create a bot id
    bot_id = create_bot_id(channel_id=channel_id_updated)

    # Upsert the bot user
    await server_client.upsert_users(
        UserRequest(id=bot_id, name="AI Bot", role="admin")
    )

    # Create a channel
    channel = server_client.chat.channel(request.channel_type, channel_id_updated)

    # Add the bot to the channel
    try:
        await channel.update(add_members=[ChannelMemberRequest(user_id=bot_id)])
    except Exception as error:
        print("Failed to add members to the channel: ", error)
        await server_client.aclose()
        response.status_code = 405
        response.body = str.encode(
            json.dumps({"error": "Not possible to add the AI to distinct channels"})
        )
        return response

    # Create an agent
    # agent = AnthropicAgent(server_client, channel)
    agent = OpenAIAgent(server_client, channel)

    # Clean up any old bot we might have
    if bot_id in agents:
        print("Disposing agent")
        await agents[bot_id].dispose()

    # Add agent to our agents
    agents[bot_id] = agent

    return {"message": "AI agent started"}


@app.post("/stop-ai-agent")
async def stop_ai_agent(request: StopAgentRequest):
    """
    This endpoint stops an AI agent for a given channel.
    It removes the agent from the agents dictionary and closes the server client.
    """
    server_client = AsyncStream(api_key=api_key, api_secret=api_secret)

    bot_id = create_bot_id(request.channel_id)

    if bot_id in agents:
        await agents[bot_id].dispose()
        del agents[bot_id]

    channel = server_client.chat.channel("messaging", request.channel_id)
    await channel.update(remove_members=[bot_id])
    await server_client.aclose()
    return {"message": "AI agent stopped"}


@app.post("/new-message")
async def new_message(request: Request, response: Response):
    """
    This endpoint handles a new message from the client.
    It verifies the webhook signature, then cleans the channel id and creates a bot id.
    It then checks if the bot id is in the agents dictionary and if it is, it handles the message.
    """
    body = await request.body()
    signature = request.headers.get("x-signature", "")
    if not verify_webhook_signature(body, signature, api_secret):
        response.status_code = 401
        return {"error": "Invalid signature"}

    event = NewMessageRequest.model_validate_json(body)
    print(event)
    if not event.cid:
        return {"error": "Missing required fields", "code": 400}

    channel_id = clean_channel_id(event.cid)
    bot_id = create_bot_id(channel_id=channel_id)

    if bot_id in agents:
        if not agents[bot_id].processing:
            await agents[bot_id].handle_message(event)
        else:
            print("AI agent is already processing a message")
    else:
        print("AI agent not found for bot", bot_id)


@app.get("/get-ai-agents")
async def get_ai_agents():
    """
    This endpoint returns a list of all the AI agents.
    """
    return {"agents": list(agents.keys())}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8001)
