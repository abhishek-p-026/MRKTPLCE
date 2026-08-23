import asyncio
import os
import sys

# Ensure the backend directory is in the Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'backend', 'admin')))

from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.mcp import MCPServer
from app.services.nlp.llm_client import _llm_json
from app.services.nlp.prompts import render_orchestration_generation_prompt
import json


async def main():
    async with AsyncSessionLocal() as db:
        print("Connecting to database...")

        result = await db.execute(
            select(MCPServer).where(MCPServer.name == 'tavily')
        )
        server = result.scalar_one_or_none()

        if not server:
            print("❌ Error: 'tavily' server not found in database.")
            return

        print(f"✅ Found server '{server.name}'")

        caps = server.capabilities or {}
        print("DEBUG caps type:", type(caps))
        print("DEBUG caps raw:", repr(caps)[:100])
        
        if isinstance(caps, str):
            try:
                caps = json.loads(caps)
            except Exception:
                caps = {}
                
        tools = caps.get('tools', [])
        print(f"✅ Found {len(tools)} tools in capabilities.")

        prompt = render_orchestration_generation_prompt(
            server.name,
            server.description,
            json.dumps(caps)[:2000]
        )

        print("✅ Prompt rendered successfully. Calling LLM...\n")

        try:
            metadata = await _llm_json([
                {
                    "role": "system",
                    "content": "You are a technical analyst. Output ONLY valid JSON matching the exact requested schema."
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ])

            print("\n🎉 LLM Success! Here is what it returned:")
            print(json.dumps(metadata, indent=2, ensure_ascii=False))

        except Exception as e:
            print(f"\n❌ LLM FAILED: {type(e).__name__} - {str(e)}")


if __name__ == "__main__":
    asyncio.run(main())