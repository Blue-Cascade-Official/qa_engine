import os
from openai import OpenAI
from .config import OPENAI_MODEL

def ask(agent_key, system, user):
    key=os.getenv("OPENAI_API_KEY")
    if not key: raise RuntimeError("OPENAI_API_KEY is missing. Add it to .env and restart.")
    model=os.getenv(agent_key+"_AGENT_MODEL") or OPENAI_MODEL
    client=OpenAI(api_key=key)
    response=client.chat.completions.create(
      model=model, temperature=0.1,
      messages=[{"role":"system","content":system},{"role":"user","content":user}]
    )
    return response.choices[0].message.content or ""
