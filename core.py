import datetime
import json
import re
import time
from decimal import Decimal
from typing import Any

import pandas as pd
from llmx import llm

from agent.agent_builder import build_agent
from agent.agent_runner import ask_question
from agent.call_gpt import get_gpt_response
from lida.components import Manager
from lida.datamodel import TextGenerationConfig

# Initialize LLM (OpenAI) and LIDA Manager
text_gen = llm("openai")  # for openai
lida = Manager(text_gen=llm("openai", api_key=None))  # API key can be added
textgen_config = TextGenerationConfig(n=1, temperature=0.5, model="gpt-4.1", use_cache=True)

def process_query(
        db_uri="sqlite:///Chinook.db",
        llm_name="openai:gpt-4.1",
        question="Which 10 genres are the most popular by sales volume, and what is the average price per track in each?"
):
    """
    Main pipeline for:
    1. Querying the database via LangChain agent.
    2. Cleaning/parsing result into DataFrame.
    3. Using GPT to reformat headers.
    4. Generating summary, insights, visualizations, and explanations via LIDA.
    """

    agent = build_agent(db_uri, llm_name)
    trace_log, final_answer, search_result = ask_question(agent, question)
    print(final_answer)

    # Handle empty query result
    if not search_result:
        return {
            "final_answer": "No data matched your query. Please try asking a different question.",
            "json_result": [],
            "goals": [],
            "chart_code_list": [],
            "chart_base64_list": [],
            "explanation_list": [],
            "trace_log": trace_log,
            "df": pd.DataFrame()
        }

    # Safely evaluate the search result into Python object
    eval_globals = {
        "__builtins__": {},
        "Decimal": Decimal,
        "datetime": datetime,
        "timezone": datetime.timezone,
        "timedelta": datetime.timedelta,
    }
    try:
        # NOTE: repr-eval, sandboxed to Decimal/datetime with no builtins — needed because the
        # agent returns a stringified row repr. The real fix is structured tool output; see IMPROVEMENTS.md.
        search_result = eval(search_result, eval_globals)
    except Exception as e:
        print("⚠️ Failed to parse search_result:", e)
        # Was `exit(1)` — that killed the whole web server on any bad row. Return a clean error instead.
        return {
            "final_answer": "Sorry — I couldn't parse the query result. Please try rephrasing your question.",
            "json_result": [], "goals": [], "chart_code_list": [],
            "chart_base64_list": [], "explanation_list": [], "trace_log": trace_log,
            "df": pd.DataFrame(),
        }

    df = pd.DataFrame(search_result)

    # Clean NaN std columns (avoid LIDA error)
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            if df[col].std() != df[col].std():  # NaN std check
                df[col] = df[col].fillna(0)

    # Serialize rows for the header-refinement prompt — kept in memory (removed the shared
    # json_output/output.json write, which was a race condition under concurrent users).
    json_str = df.to_json(orient="records", force_ascii=False, indent=2)

    # Prepare GPT input for header refinement
    prompt = "You are a data analyst and json master. Please read the following JSON file and the user query process, and then complete the table headers for the JSON. Only output the new json content!"
    gpt_input = "This is json content:\n" + json_str + "\n//// This is user query process:\n" + "\n".join(
        map(str, trace_log))

    # Function: get cleaned JSON via GPT, retrying if needed
    def get_clean_json_from_gpt(prompt, gpt_input, max_retries=5):
        for attempt in range(1, max_retries + 1):
            print(f"🔁 Attempt {attempt}...")
            json_response = get_gpt_response(prompt, gpt_input)
            clean_json_data = extract_json_array(json_response)
            if clean_json_data is not None:
                print("✅ Valid JSON extracted.")
                json_str_output = json.dumps(clean_json_data, indent=2, ensure_ascii=False)
                return json_str_output

            print("❌ Invalid JSON format. Retrying...\n")
            print(json_response)
            time.sleep(0.5)
        print("❌ Failed to extract valid JSON after max retries.")
        return None

    # Function: extract list of dicts from GPT output
    def extract_json_array(response_text):
        match = re.search(r'\[\s*{.*?}\s*]', response_text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
        return None

    # Get cleaned JSON output
    json_str_output = get_clean_json_from_gpt(prompt, gpt_input)
    data_list = json.loads(json_str_output)
    df = pd.DataFrame(data_list)

    # Parse datetime objects
    for col in df.columns:
        if df[col].dtype == 'object' and df[col].apply(lambda x: isinstance(x, datetime.datetime)).any():
            df[col] = pd.to_datetime(df[col])

    print(df)

    # Use LIDA to summarize the data
    summary = lida.summarize(df, textgen_config=textgen_config)
    print("summary got!!!!!!!")

    # Generate data exploration goals (questions)
    goals = lida.goals(summary, n=2)
    goals.insert(0, question)
    print("goals got!!!!!!!")

    # Generate visualizations and explanations for each goal
    chart_code_list = []
    chart_base64_list = []
    explanation_list = []

    for idx, goal in enumerate(goals):
        print(f"🚀 Generating chart for goal {idx + 1}")
        success = False
        for attempt in range(10):
            try:
                charts = lida.visualize(summary=summary, goal=goal, library="matplotlib")
                if charts:
                    chart = charts[0]
                    explanation_raw = lida.explain(code=chart.code)
                    explanation = " ".join(
                        item["explanation"]
                        for sublist in explanation_raw
                        for item in sublist
                        if isinstance(item, dict) and "explanation" in item
                    )

                    # Use GPT to rewrite explanation for end-users
                    prompt = (
                        "You are a data analyst and showing a figure to the user. "
                        "Read the following explanation generated by Lida about a chart. "
                        "Rewrite it into clear and fluent English that an average viewer of the chart can easily understand. "
                        "The rewritten explanation should help someone interpret the chart just by looking at it, without referring to any code. "
                        "It should be one coherent paragraph — not a list or bullet points. "
                        "Make the content informative but concise, avoiding unnecessary repetition. "
                        "Start the explanation with 'Explanation:' and end with 'Explanation end.'."
                    )
                    user_explanation = explanation  # fallback to the raw text if the rewrite fails
                    for i in range(3):
                        try:
                            response = get_gpt_response(prompt, explanation)
                            match = re.search(r'Explanation:(.*?)Explanation end\.', response, re.DOTALL)
                            if match:
                                user_explanation = match.group(1).strip()
                                break
                        except Exception as e:
                            print(f"⚠️ Explanation rewrite attempt {i + 1} failed: {e}")
                        time.sleep(0.5)

                    chart_code_list.append(chart.code)
                    chart_base64_list.append(chart.raster)
                    # BUG FIX: this previously appended the RAW `explanation` (and re-called GPT once,
                    # discarding the result) — so the whole user-friendly rewrite above did nothing and
                    # every chart cost an extra wasted API call. Now the rewritten text is actually used.
                    explanation_list.append(user_explanation)
                    success = True
                    break
            except Exception as e:
                print(f"⚠️ Attempt {attempt + 1} failed with error: {e}")
                time.sleep(0.2)

        if not success:
            print(f"⚠️ Failed to generate chart for goal {idx + 1}, inserting empty.")
            chart_code_list.append("")
            chart_base64_list.append("")
            explanation_list.append("")

    # Return all results for use in Flask or elsewhere
    return {
        "final_answer": final_answer,
        "json_result": data_list,
        "goals": goals,
        "chart_code_list": chart_code_list,
        "chart_base64_list": chart_base64_list,
        "explanation_list": explanation_list,
        "trace_log": trace_log,
        "df": df
    }

# Utility to format LIDA goal object
def format_goal(goal: Any) -> str:
    if isinstance(goal, str):
        return goal
    elif hasattr(goal, "question"):
        return str(goal.question)
    return str(goal)

# Utility to format LIDA explanation object
def format_explanation(expl: Any) -> str:
    if isinstance(expl, str):
        return expl
    try:
        lines = []
        for block in expl[0]:
            section = block.get('section', '')
            explanation = block.get('explanation', '')
            lines.append(f"[{section}] {explanation}")
        return "\n".join(lines)
    except Exception:
        return str(expl)
