import os
from openai import OpenAI

client = OpenAI()  # reads OPENAI_API_KEY from the environment

# Swappable via env so you can trade cost/quality without editing code.
MODEL = os.environ.get("EXPLAINDB_MODEL", "gpt-4.1")

def get_gpt_response(prompt: str, user_content: str) -> str:
    response = client.responses.create(
        model=MODEL,
        input=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_content}
        ],
        text={
            "format": {
                "type": "text"
            }
        },
        reasoning={},
        tools=[],
        temperature=0.05,
        max_output_tokens=16384,
        top_p=1,
        store=True
    )
    return response.output[0].content[0].text
