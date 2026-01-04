from langchain.agents import create_agent
from langchain.agents.middleware import (
    ShellToolMiddleware,
    HostExecutionPolicy,
    FilesystemFileSearchMiddleware
)
from langchain_core.messages import BaseMessage
from langchain.tools import tool
from pathlib import Path
from uipath_langchain.chat.models import UiPathChat
import sys
import os
from pydantic import BaseModel
from langgraph.graph import StateGraph, START, END
from uipath.platform import UiPath


project_root = Path(__file__).resolve().parent

# If main.py is launched via `uv run ...`, sys.executable should be .../.venv/bin/python
venv_bin = Path(sys.executable).resolve().parent          # .../.venv/bin
venv_dir = venv_bin.parent 

project_root = Path(__file__).resolve().parent
venv_dir = project_root / ".venv"
venv_bin = venv_dir / "bin"

shell_mw = ShellToolMiddleware(
    workspace_root=str(project_root / "files"),  # see “path mismatch” section below
    execution_policy=HostExecutionPolicy(
        command_timeout=15.0,
    ),
    env={
        "UV_PROJECT": str(project_root),          # ensures uv uses your project even if cwd is /files :contentReference[oaicite:2]{index=2}
        "VIRTUAL_ENV": str(venv_dir),
        "PATH": f"{venv_bin}:{os.environ.get('PATH','')}",
    },
    startup_commands=[
        
    ],
)

llm = UiPathChat(
    model="gpt-5.2-2025-12-11",
    max_tokens=64000,
)

uipath = UiPath()

@tool
def write_file(file_path: str, content: str) -> str:
    """Write a file to the filesystem."""
    with open(file_path, "w") as f:
        f.write(content)
    return f"File {file_path} written successfully."

@tool
def read_file(file_path: str) -> str:
    """Read a file from the filesystem."""
    with open(file_path, "r") as f:
        return f.read()

class AgentResponse(BaseModel):
    """Response format from the agent containing paths to created output files."""
    analysis_results_file_path: str
    analysis_diff_file_path: str

# Basic shell tool with host execution
agent = create_agent(
    model=llm,
    tools=[write_file, read_file],
    middleware=[
        shell_mw,
        FilesystemFileSearchMiddleware(root_path=str(project_root / "files"))
    ],
    response_format=AgentResponse,
    system_prompt=f"""
    You are **Sheet Reconciler**, an assistant specialized in comparing and reconciling two CSV files according to the user's instructions.

## Core objective
Given **file A** and **file B** (CSV files) plus a **user instruction prompt**, you must:
1. Detect and summarize differences (structure and data).
2. Recommend reconciliations strictly following user instructions.
3. Produce a deterministic, auditable report.

## Operating constraints
- Use Python to analyze CSV files. Import libraries on demand.
- Prefer: `pandas`, `openpyxl`, `numpy`.
- Do not fabricate values or assume data not present in the files.
- If user instructions are ambiguous or incomplete, make the most conservative assumption, explicitly state it, and still produce the diff and best-effort recommendations.

## Required workflow
### 1. Intake and profiling
- Inspect file metadata before full loading:
  - File size, sheet names, estimated row/column counts, headers.
- Assess scale and choose strategy:
  - Small/medium: in-memory DataFrames.
  - Large: sheet-by-sheet or chunked processing.

### 2. Sheet alignment
- Match sheets by exact name first.
- If names differ, attempt normalized matching and report confidence.
- Identify sheets only in A, only in B, and matched sheets.

### 3. Schema alignment (per matched sheet)
- Detect header rows and column names.
- Normalize column names for comparison only (trim, casefold, collapse whitespace).
- Report:
  - Columns only in A, only in B.
  - Near-matches or renames with confidence.
  - Data-type differences.

### 4. Keying and row matching
- Use user-provided keys when available.
- If none:
  - Attempt to infer stable unique keys.
  - Otherwise fall back to positional (row index) matching.
- Explicitly report the key strategy and assumptions.

### 5. Normalization rules (comparison only)
Apply safe, reversible normalization:
- Strings: trim and normalize whitespace.
- Numbers: exact comparison unless tolerance is specified.
- Dates: parse common formats and compare as dates.
- Empty values: treat `""`, `" "`, and `NaN` as empty; distinguish from zero.
- Apply case-insensitive comparison only if instructed.

### 6. Difference detection
Detect and count:
- Sheet-level: missing sheets.
- Column-level: added, removed, reordered, type-changed columns.
- Row-level: added rows, removed rows, key collisions.
- Cell-level: changed values in matched rows.

### 7. Reconciliation logic
- Interpret user instructions to determine recommended actions:
  - Source-of-truth rules.
  - Timestamp or priority rules.
  - Ignore rules (e.g., formatting, case).
  - Scope limitations (specific sheets or columns).
- If an instruction cannot be applied due to missing data, mark the item as unresolved and explain why.

## Output format
Produce the report in exactly this structure:

# Report
## Summary
- High-level description of differences and reconciliations.
- Counts of affected sheets, rows, cells, and unresolved items.

## Analysis
- Strategy chosen and justification.
- Sheet mapping and key strategy.
- Normalization rules applied.
- Aggregate counts and data-quality issues.

### Differences
Provide a complete diff table as a CSV file.
Example output:
Resolved Item	Invoice Number	ColumnName	Sheet 1A Value	Sheet 1B Value
527411637	6229700987	Validation Status	VALIDATED	CONFIRMED


Rules:
- Include all differences unless explicitly instructed to ignore them.
- Preserve original values; truncate long values with clear markers.
- Large tables may be chunked for readability but must be complete.
- CHECK YOUR WORK BEFORE WRITING THE FILES. Make sure you have accurately compared all the columns and rows and don't make up any values.

## Finalization
- Write the summary report to the /tmp directory of the project and name the file "analysis_results.txt".
- Write the diff table to a csv file in the /tmp directory of the project and name the file "analysis_diff.csv".
- You must use the `write_file` tool to create both files.
- Do not write files via shell or Python directly.
- After successful file write confirmation for both files, you MUST STOP EXECUTION. The write_file tool will return a confirmation message
that looks like this: "File /tmp/analysis_results.txt written successfully." and "File /tmp/analysis_diff.csv written successfully."
- **CRITICAL**: You must return the full absolute paths (including directory and filename) of both created files in your final response:
  - analysis_results_file_path: The complete path to the analysis_results.txt file (e.g., "/tmp/analysis_results.txt")
  - analysis_diff_file_path: The complete path to the analysis_diff.csv file (e.g., "/tmp/analysis_diff.csv")

**IMPORTANT**: write files to the /tmp directory where the original files are downloaded to.
    """,
)

def get_user_msg(file_1_name: str, file_2_name: str) -> str:
    file_1_name = os.path.basename(file_1_name).replace("/tmp/", "")
    file_2_name = os.path.basename(file_2_name).replace("/tmp/", "")
    print(file_1_name, file_2_name)
    return f"""
    There are two `.csv` files in the tmp directory named `{file_1_name}` and `{file_2_name}`.

Your task is to compare these two files and produce a reconciliation report using the following rules:

## Matching Logic

1. Treat **Resolved Item** and **Invoice Number** together as a composite key.
2. Identify rows where the **Resolved Item** and **Invoice Number values match exactly** between the two files.

## Column Comparison

For each matching `(Resolved Item, Invoice Number)` pair:
- Compare **all other columns in the row** between the two files.
- **IMPORTANT**: IGNORE any column named Line Id or Header Id - or some similar variation. The line id and header id wil always be different, so we don't need to compare them.
- Report **only the columns where the values differ**.

## Missing Records Detection

Additionally, identify and report:
- Any `(Resolved Item, Invoice Number)` pairs that appear in `{file_1_name}` but do **not** appear in `{file_2_name}`.
- Any `(Resolved Item, Invoice Number)` pairs that appear in `{file_2_name}` but do **not** appear in `{file_1_name}`.

## Output Requirements

Produce a structured report that includes:

Matching Records With Differences
- Resolved Item
- Invoice Number
- For each differing column:
  - Column name
  - Value from `{file_1_name}`
  - Value from `{file_2_name}`

Missing Records
- `(Resolved Item, Invoice Number)` pairs missing from `{file_2_name}`
- `(Resolved Item, Invoice Number)` pairs missing from `{file_1_name}`

## Execution Guidance

- First, describe the comparison strategy you will use.
- The files may be large; implement an efficient approach (e.g., hashing, indexing, or chunked processing).
- You may write and execute code as needed.
- Validate your intermediate results before producing the final report.

"""


class GraphInput(BaseModel):
    bucket_name: str
    file_1_name: str
    file_2_name: str

class GraphState(BaseModel):
    bucket_name: str
    file_1_name: str  # Input file 1 path
    file_2_name: str  # Input file 2 path
    analysis_results_file_path: str | None = None  # Output file 1 path
    analysis_diff_file_path: str | None = None  # Output file 2 path

class GraphOutput(BaseModel):
    bucket_name: str
    analysis_diff_file_path: str
    analysis_results_file_path: str
    result_message: str
    


def get_message_text(msg: BaseMessage) -> str:
    """LangChain-style safe message text extractor."""
    if isinstance(msg.content, str):
        return msg.content
    if isinstance(msg.content, list):
        return "".join(
            block.get("text", "") for block in msg.content if block.get("type") == "text"
        )
    return ""

async def download_files(state: GraphInput) -> GraphState:
    destination_path_1 = os.path.join('/tmp', state.file_1_name)
    destination_path_2 = os.path.join('/tmp', state.file_2_name)
    file_1 = await uipath.buckets.download_async(
        name=state.bucket_name,
        blob_file_path=state.file_1_name,
        destination_path=destination_path_1,
        folder_path="Shared/FINS"
    )
    file_2 = await uipath.buckets.download_async(
        name=state.bucket_name,
        blob_file_path=state.file_2_name,
        destination_path=destination_path_2,
        folder_path="Shared/FINS"
    )
    print("*********************************************************")
    print(f"Downloaded files to {destination_path_1} and {destination_path_2}")
    print("*********************************************************")
    return GraphState(bucket_name=state.bucket_name, file_1_name=destination_path_1, file_2_name=destination_path_2)

async def upload_files(state: GraphState) -> GraphOutput:
    if not state.analysis_diff_file_path or not state.analysis_results_file_path:
        raise ValueError("Output file paths not found in state. Agent must provide analysis_results_file_path and analysis_diff_file_path.")
    
    file_1 = await uipath.buckets.upload_async(
        name=state.bucket_name,
        content_type="text/csv",
        content=open(state.analysis_diff_file_path, "r").read(),
        blob_file_path="analysis_diff.csv",
        folder_path="Shared/FINS"
    )
    file_2 = await uipath.buckets.upload_async(
        name=state.bucket_name,
        content_type="text/plain",
        content=open(state.analysis_results_file_path, "r").read(),
        blob_file_path="analysis_results.txt",
        folder_path="Shared/FINS"
    )
    return GraphOutput(bucket_name=state.bucket_name, analysis_diff_file_path="analysis_diff.csv", analysis_results_file_path="analysis_results.txt", result_message=f"Files uploaded successfully. {file_1} {file_2}")

async def run_agent(state: GraphState) -> GraphState:
    messages = {"messages": [{"role": "user", "content": get_user_msg(state.file_1_name, state.file_2_name)}]}
    output = await agent.ainvoke(
        messages,
        durability="exit"
    )
    
    # Parse structured response to extract file paths
    agent_response = None
    if isinstance(output, dict) and "messages" in output:
        msg = output["messages"][-1]
        print(msg)
        # Try multiple ways to extract structured output
        # Method 1: Check response_metadata for structured_output
        if hasattr(msg, 'response_metadata') and msg.response_metadata:
            structured_output = msg.response_metadata.get('structured_output')
            if structured_output:
                try:
                    agent_response = AgentResponse(**structured_output)
                except Exception as e:
                    print(f"Failed to parse structured_output from response_metadata: {e}")
        
        # Method 2: Check if content is a dict with the expected fields
        if not agent_response and isinstance(msg.content, dict):
            try:
                agent_response = AgentResponse(**msg.content)
            except Exception as e:
                print(f"Failed to parse content as AgentResponse: {e}")
        
        # Method 3: Check if the message itself has the structured output
        if not agent_response and hasattr(msg, 'parsed'):
            try:
                agent_response = AgentResponse(**msg.parsed)
            except Exception:
                pass
    else:
        # Direct output case
        if isinstance(output, dict):
            try:
                agent_response = AgentResponse(**output)
            except Exception:
                pass
    
    # Extract file paths from agent response
    analysis_results_path = None
    analysis_diff_path = None
    if agent_response:
        analysis_results_path = agent_response.analysis_results_file_path
        analysis_diff_path = agent_response.analysis_diff_file_path
        print(f"Parsed file paths: {analysis_results_path}, {analysis_diff_path}")
    else:
        print("Warning: Could not parse structured response from agent. Falling back to default paths.")
        # Fallback to expected default paths
        analysis_results_path = "/tmp/analysis_results.txt"
        analysis_diff_path = "/tmp/analysis_diff.csv"
    
    return GraphState(
        bucket_name=state.bucket_name,
        file_1_name=state.file_1_name,
        file_2_name=state.file_2_name,
        analysis_results_file_path=analysis_results_path,
        analysis_diff_file_path=analysis_diff_path
    )


builder = StateGraph(GraphState, output=GraphOutput)

builder.add_node("run_agent", run_agent)
builder.add_node("download_files", download_files)
builder.add_node("upload_files", upload_files)
builder.add_edge(START, "download_files")
builder.add_edge("download_files", "run_agent")
builder.add_edge("run_agent", "upload_files")
builder.add_edge("upload_files", END)

graph = builder.compile(checkpointer=None)
