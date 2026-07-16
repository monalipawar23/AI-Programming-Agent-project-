import streamlit as st
from streamlit_option_menu import option_menu
from backend.gemini import ask_gemini
import time
import re
import posixpath

from auth.database import init_db
from auth.ui import show_auth_page

from chat_history.database import init_db as init_chat_history_db
from chat_history.ui import render_chat_history_sidebar, load_active_chat_messages, handle_new_message

# --------------------------------
# Page Configuration
# --------------------------------
st.set_page_config(
    page_title="AI Programming Agent",
    page_icon="🤖",
    layout="wide"
)

# --------------------------------
# Authentication
# --------------------------------
# Full registration / login / forgot-password system lives in the auth/
# package (auth/database.py, auth/security.py, auth/email_service.py,
# auth/ui.py). This keeps app.py focused on the app's own features.

init_db()  # creates data/users.db and its tables on first run; no-op after that
init_chat_history_db()  # creates data/chat_history.db and its tables on first run; no-op after that

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    show_auth_page()
    st.stop()

# --------------------------------
# Guardrails
# --------------------------------

MAX_INPUT_CHARS = 20000          # cap on any single pasted-code / prompt field
MIN_REQUEST_INTERVAL = 3.0       # seconds between generation requests (basic rate limit)

# Keywords that suggest a request for clearly malicious tooling.
# This is a lightweight, best-effort filter -- not a substitute for real moderation,
# but it stops the obvious cases from being generated in a public demo.
BLOCKED_KEYWORDS = [
    "keylogger", "ransomware", "ddos", "botnet", "rootkit",
    "credential stuffing", "steal password", "steal cookies",
    "spyware", "phishing page", "sql injection attack",
    "bypass antivirus", "self-spreading", "worm virus",
]


def check_input_length(text: str, field_label: str) -> bool:
    """Return True if input is within the allowed size, otherwise show a warning."""
    if len(text) > MAX_INPUT_CHARS:
        st.warning(
            f"{field_label} is {len(text):,} characters, which is over the "
            f"{MAX_INPUT_CHARS:,} character limit. Please shorten it and try again."
        )
        return False
    return True


def check_rate_limit() -> bool:
    """Basic cooldown so one click storm can't hammer the local model."""
    last_call = st.session_state.get("last_request_time", 0)
    elapsed = time.time() - last_call

    if elapsed < MIN_REQUEST_INTERVAL:
        wait = MIN_REQUEST_INTERVAL - elapsed
        st.warning(f"Please wait {wait:.1f}s before making another request.")
        return False

    st.session_state.last_request_time = time.time()
    return True


def check_not_malicious(task_description: str) -> bool:
    """Very lightweight keyword screen for obviously malicious code requests."""
    lowered = task_description.lower()

    for keyword in BLOCKED_KEYWORDS:
        if keyword in lowered:
            st.error(
                "This request looks like it's asking for malicious tooling, "
                "which this app won't generate. If this was a false positive, "
                "please rephrase your request."
            )
            return False

    return True


def sanitize_zip_path(path: str) -> str:
    """
    Prevent path traversal / absolute-path injection when writing AI-returned
    file paths into a zip archive (e.g. '../../etc/passwd' or '/etc/passwd').
    """
    # Normalize slashes and strip any leading slashes
    cleaned = path.replace("\\", "/").lstrip("/")

    # Resolve '.' and '..' segments, then strip any remaining leading '../'
    cleaned = posixpath.normpath(cleaned)
    while cleaned.startswith("../"):
        cleaned = cleaned[3:]
    cleaned = cleaned.lstrip("/")

    if cleaned in ("", ".", ".."):
        cleaned = "file.txt"

    return cleaned


def valid_endpoint_url(url: str) -> bool:
    """Basic sanity check for the LM Studio endpoint URL format."""
    return bool(re.match(r"^https?://[^\s]+$", url.strip()))

# --------------------------------
# Global CSS (buttons, cards, text areas, header)
# --------------------------------
st.markdown("""
<style>

/* Buttons */
.stButton>button {
    border-radius: 8px;
    padding: 0.5em 1.5em;
    font-weight: 600;
    border: none;
    transition: 0.2s ease;
}
.stButton>button:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(0,0,0,0.12);
}

/* Download buttons */
.stDownloadButton>button {
    border-radius: 8px;
    font-weight: 600;
    transition: 0.2s ease;
}
.stDownloadButton>button:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(0,0,0,0.12);
}

/* Text areas / inputs */
.stTextArea textarea, .stTextInput input {
    border-radius: 8px;
}

/* Metric cards */
div[data-testid="stMetric"] {
    background-color: var(--secondary-background-color);
    border: 1px solid rgba(128,128,128,0.2);
    border-radius: 12px;
    padding: 16px 20px;
}

/* Expander (Project Generator file list) */
div[data-testid="stExpander"] {
    border-radius: 10px;
}

/* Sidebar title spacing */
section[data-testid="stSidebar"] .block-container {
    padding-top: 1.5rem;
}

</style>
""", unsafe_allow_html=True)

# --------------------------------
# Sidebar Navigation
# --------------------------------
with st.sidebar:

    st.markdown("### 🤖 AI Programming Agent")
    st.markdown("---")

    menu = option_menu(
        menu_title=None,
        options=[
            "Home",
            "AI Chat",
            "Code Generator",
            "Code Explainer",
            "Debugger",
            "Code Converter",
            "Documentation Generator",
            "Project Generator",
            "Settings",
        ],
        icons=[
            "house",
            "chat-dots",
            "code-slash",
            "book",
            "bug",
            "arrow-left-right",
            "file-earmark-text",
            "folder2-open",
            "gear",
        ],
        default_index=0,
        styles={
            "container": {"padding": "0", "background-color": "transparent"},
            "icon": {"font-size": "16px"},
            "nav-link": {
                "font-size": "15px",
                "text-align": "left",
                "margin": "2px 0",
                "border-radius": "8px",
            },
            "nav-link-selected": {"font-weight": "600"},
        },
    )

    st.markdown("---")

    _display_name = st.session_state.get("user_full_name") or st.session_state.get("user_email", "user")
    st.caption(f"Signed in as **{_display_name}**")
    st.caption(st.session_state.get("user_email", ""))

    if st.button("Log out", use_container_width=True):
        # Clear the whole session so nothing from this user's session leaks
        # into the next sign-in (chat history, generated code, settings, etc.)
        st.session_state.clear()
        st.session_state.authenticated = False
        st.rerun()

# Map language to file extension, reused by Code Generator's download button
LANGUAGE_EXTENSIONS = {
    "Python": "py",
    "C": "c",
    "C++": "cpp",
    "Java": "java",
    "JavaScript": "js",
    "HTML": "html",
    "CSS": "css",
    "SQL": "sql",
}

# --------------------------------
# Home
# --------------------------------
if menu == "Home":

    st.title("🤖 AI Programming Agent")

    st.markdown(
        "##### Your all-in-one AI coding companion — "
        "generate, explain, debug, convert, and document code without leaving the browser."
    )

    st.markdown(
        "Built for students, hobbyists, and developers who want a faster way to "
        "go from an idea or a broken script to working, documented code — "
        "all backed by a local LLM through LM Studio, no cloud API key required."
    )

    col1, col2, col3 = st.columns(3)

    with col1:
        st.metric("Languages", "20+")

    with col2:
        st.metric("Features", "8")

    with col3:
        st.metric("Version", "1.0")

    st.markdown("---")
    st.subheader("What you can do here")

    feat_col1, feat_col2 = st.columns(2)

    with feat_col1:
        st.markdown("""
**💬 AI Chat**
Ask any programming question and get a direct answer.

**💻 Code Generator**
Describe what you want to build — get complete, runnable code.

**📖 Code Explainer**
Paste code, get a plain-language or line-by-line breakdown.

**🐞 Debugger**
Paste buggy code (and an error, if you have one) — get the root cause and a fix.
""")

    with feat_col2:
        st.markdown("""
**🔄 Code Converter**
Translate code between languages, using idiomatic conventions.

**📄 Documentation Generator**
Auto-generate docstrings, inline comments, or a full README.

**📂 Project Generator**
Describe a small project — get a scaffolded folder you can download as a zip.

**⚙ Settings**
Point the app at your local LM Studio model and tune generation parameters.
""")

    st.markdown("---")
    st.subheader("Quick start")
    st.markdown("""
1. Open **Settings** and confirm your LM Studio endpoint is running, then hit **Test Connection**.
2. Pick a tool from the sidebar based on what you need — generate, explain, debug, convert, or document.
3. Paste your code or describe your task, then hit the action button. Results appear below, ready to copy or download.
""")


# --------------------------------
# AI Chat
# --------------------------------
elif menu == "AI Chat":

    st.title("💬 AI Programming Assistant")

    # Chats are saved per signed-in user (falls back to "guest" if somehow
    # not set, though the auth gate above means user_email is always present).
    user_id = st.session_state.get("user_email", "guest")

    # Chat History panel: New Chat / list of past chats / rename / delete / clear all.
    # Rendered into the same sidebar as the page navigation, only on this page.
    with st.sidebar:
        render_chat_history_sidebar(user_id)

    # Render the currently active conversation (empty list for a fresh "New Chat").
    for message in load_active_chat_messages():

        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    prompt = st.chat_input("Ask your programming question...")

    if prompt:

        with st.chat_message("user"):
            st.markdown(prompt)

        response = ask_gemini(prompt)

        with st.chat_message("assistant"):
            st.markdown(response)

        # Persists the turn to SQLite, creating a new chat (with an
        # auto-generated title) the first time this conversation is used.
        handle_new_message(user_id, prompt, response)

        # Rerun so the sidebar re-sorts (this chat moves to the top) and,
        # for a brand-new chat, shows its freshly generated title.
        st.rerun()


# --------------------------------
# Code Generator
# --------------------------------
elif menu == "Code Generator":

    st.title("💻 AI Code Generator")

    language = st.selectbox(
        "Programming Language",
        [
            "Python",
            "C",
            "C++",
            "Java",
            "JavaScript",
            "HTML",
            "CSS",
            "SQL"
        ]
    )

    st.caption("Describe the program in plain English — be as specific as you can about behavior and inputs.")

    task = st.text_area(
        "Describe what you want to build",
        placeholder="Example: Create a calculator using Tkinter"
    )

    if st.button("Generate Code", type="primary"):

        if not task:

            st.warning("Please enter a task.")

        elif not check_input_length(task, "Task description"):
            pass

        elif not check_not_malicious(task):
            pass

        elif not check_rate_limit():
            pass

        else:

            prompt = f"""
You are an expert {language} programmer.

Generate ONLY the complete working code.

Rules:
- Do not explain.
- Do not use markdown.
- Do not write ``` markers.
- Write clean, production-quality code.
- Add comments where needed.
- Make sure the code runs without syntax errors.

Task:
{task}
"""

            try:

                with st.spinner("Generating Code..."):

                    response = ask_gemini(prompt)

                # Save to session_state so the download button
                # (which triggers a rerun) doesn't lose the result
                st.session_state.generated_code = response
                st.session_state.generated_language = language

                st.toast("Code generated successfully.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "generated_code" in st.session_state:

        st.subheader("Generated Code")

        st.code(
            st.session_state.generated_code,
            language=st.session_state.generated_language.lower()
        )

        ext = LANGUAGE_EXTENSIONS.get(st.session_state.generated_language, "txt")

        st.download_button(
            label="⬇️ Download Code",
            data=st.session_state.generated_code,
            file_name=f"generated_code.{ext}",
            mime="text/plain"
        )

    else:

        st.info("Your generated code will appear here once you describe a task and click **Generate Code**.")


# --------------------------------
# Code Explainer
# --------------------------------
elif menu == "Code Explainer":

    st.title("📖 Code Explainer")

    language = st.selectbox(
        "Programming Language",
        [
            "Python",
            "C",
            "C++",
            "Java",
            "JavaScript",
            "HTML",
            "CSS",
            "SQL"
        ]
    )

    st.caption("Paste any snippet — we'll walk through what it does before you commit to reading it line by line.")

    code_input = st.text_area(
        "Paste the code you want explained",
        height=300,
        placeholder="Paste your code here..."
    )

    detail_level = st.radio(
        "Explanation Detail",
        ["Simple Summary", "Detailed Line-by-Line"],
        horizontal=True
    )

    if st.button("Explain Code", type="primary"):

        if not code_input:

            st.warning("Please paste some code first.")

        elif not check_input_length(code_input, "Code"):
            pass

        elif not check_rate_limit():
            pass

        else:

            if detail_level == "Simple Summary":
                instructions = """
Explain what this code does in a short, clear summary
(purpose, inputs, outputs, and overall logic).
Keep it to a few paragraphs, no line-by-line breakdown.
"""
            else:
                instructions = """
Explain this code line-by-line (or block-by-block for
long files). For each part, describe what it does and why.
Then give a short overall summary at the end.
"""

            prompt = f"""
You are an expert {language} programmer and teacher.

{instructions}

Format your answer with markdown headings and bullet points
where helpful. Do not rewrite the code, only explain it.

Code:
{code_input}
"""

            try:

                with st.spinner("Analyzing Code..."):

                    response = ask_gemini(prompt)

                st.session_state.explanation = response

                st.toast("Explanation ready.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "explanation" in st.session_state:

        st.subheader("Explanation")

        st.markdown(st.session_state.explanation)

    else:

        st.info("Your explanation will appear here once you paste code and click **Explain Code**.")


# --------------------------------
# Debugger
# --------------------------------
elif menu == "Debugger":

    st.title("🐞 Debugger")

    language = st.selectbox(
        "Programming Language",
        [
            "Python",
            "C",
            "C++",
            "Java",
            "JavaScript",
            "HTML",
            "CSS",
            "SQL"
        ]
    )

    st.caption("Paste the broken code and, if you have one, the exact error message for a faster diagnosis.")

    code_input = st.text_area(
        "Paste the buggy code",
        height=250,
        placeholder="Paste your code here..."
    )

    error_input = st.text_area(
        "Paste the error message (optional)",
        height=100,
        placeholder="Example: TypeError: unsupported operand type(s)..."
    )

    if st.button("Debug Code", type="primary"):

        if not code_input:

            st.warning("Please paste some code first.")

        elif not check_input_length(code_input, "Code"):
            pass

        elif not check_rate_limit():
            pass

        else:

            error_section = f"\nError Message:\n{error_input}" if error_input else "\nNo error message provided. Inspect the code for bugs."

            prompt = f"""
You are an expert {language} programmer and debugger.

Analyze the following code and find the bug(s).
{error_section}

Respond in this exact format:

### Root Cause
Explain what is causing the bug in plain language.

### Fixed Code
Provide the complete corrected code in a single code block.

### What Changed
A short bullet list of the specific changes you made.

Code:
{code_input}
"""

            try:

                with st.spinner("Debugging Code..."):

                    response = ask_gemini(prompt)

                st.session_state.debug_result = response

                st.toast("Debug report ready.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "debug_result" in st.session_state:

        st.subheader("Debug Report")

        st.markdown(st.session_state.debug_result)

    else:

        st.info("Your debug report will appear here once you paste code and click **Debug Code**.")


# --------------------------------
# Code Converter
# --------------------------------
elif menu == "Code Converter":

    st.title("🔄 Code Converter")

    LANGUAGES = [
        "Python",
        "C",
        "C++",
        "Java",
        "JavaScript",
        "HTML",
        "CSS",
        "SQL"
    ]

    col1, col2 = st.columns(2)

    with col1:
        source_language = st.selectbox("From Language", LANGUAGES, index=0)

    with col2:
        target_language = st.selectbox("To Language", LANGUAGES, index=3)

    st.caption("We preserve the original logic and use idiomatic conventions for the target language.")

    code_input = st.text_area(
        "Paste the code you want to convert",
        height=300,
        placeholder="Paste your code here..."
    )

    if st.button("Convert Code", type="primary"):

        if not code_input:

            st.warning("Please paste some code first.")

        elif source_language == target_language:

            st.warning("Source and target languages are the same. Pick a different target.")

        elif not check_input_length(code_input, "Code"):
            pass

        elif not check_rate_limit():
            pass

        else:

            prompt = f"""
You are an expert programmer fluent in both {source_language} and {target_language}.

Convert the following {source_language} code into equivalent {target_language} code.

Rules:
- Preserve the original logic and behavior exactly.
- Do not explain.
- Do not use markdown.
- Do not write ``` markers.
- Use idiomatic {target_language} conventions, not a literal line-by-line translation.
- Add comments where the conversion isn't obvious.

Code:
{code_input}
"""

            try:

                with st.spinner(f"Converting {source_language} to {target_language}..."):

                    response = ask_gemini(prompt)

                st.session_state.converted_code = response
                st.session_state.converted_language = target_language

                st.toast("Conversion complete.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "converted_code" in st.session_state:

        st.subheader("Converted Code")

        st.code(
            st.session_state.converted_code,
            language=st.session_state.converted_language.lower()
        )

        ext = LANGUAGE_EXTENSIONS.get(st.session_state.converted_language, "txt")

        st.download_button(
            label="⬇️ Download Code",
            data=st.session_state.converted_code,
            file_name=f"converted_code.{ext}",
            mime="text/plain"
        )

    else:

        st.info("Your converted code will appear here once you paste code and click **Convert Code**.")


# --------------------------------
# Documentation Generator
# --------------------------------
elif menu == "Documentation Generator":

    st.title("📄 Documentation Generator")

    language = st.selectbox(
        "Programming Language",
        [
            "Python",
            "C",
            "C++",
            "Java",
            "JavaScript",
            "HTML",
            "CSS",
            "SQL"
        ]
    )

    doc_type = st.radio(
        "Documentation Type",
        ["Inline Comments + Docstrings", "README.md"],
        horizontal=True
    )

    st.caption("Choose inline docs to annotate the code itself, or a README to describe the project as a whole.")

    code_input = st.text_area(
        "Paste the code you want documented",
        height=300,
        placeholder="Paste your code here..."
    )

    if st.button("Generate Documentation", type="primary"):

        if not code_input:

            st.warning("Please paste some code first.")

        elif not check_input_length(code_input, "Code"):
            pass

        elif not check_rate_limit():
            pass

        else:

            if doc_type == "Inline Comments + Docstrings":

                instructions = f"""
Add clear docstrings and inline comments to this {language} code.

Rules:
- Return the COMPLETE code with documentation added.
- Do not remove or change any existing logic.
- Do not use markdown.
- Do not write ``` markers.
- Use {language}'s standard documentation conventions
  (e.g. docstrings for Python, Javadoc for Java, JSDoc for JavaScript).
"""

            else:

                instructions = f"""
Write a README.md for this {language} project based on the code below.

Include, where relevant:
- A short project title and description
- Features
- Installation / setup instructions
- Usage example
- Any notable functions or components

Format the output as valid markdown.
"""

            prompt = f"""
You are an expert {language} programmer and technical writer.

{instructions}

Code:
{code_input}
"""

            try:

                with st.spinner("Generating Documentation..."):

                    response = ask_gemini(prompt)

                st.session_state.doc_result = response
                st.session_state.doc_type_result = doc_type
                st.session_state.doc_language = language

                st.toast("Documentation ready.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "doc_result" in st.session_state:

        st.subheader("Generated Documentation")

        if st.session_state.doc_type_result == "Inline Comments + Docstrings":

            st.code(
                st.session_state.doc_result,
                language=st.session_state.doc_language.lower()
            )

            ext = LANGUAGE_EXTENSIONS.get(st.session_state.doc_language, "txt")

            st.download_button(
                label="⬇️ Download Documented Code",
                data=st.session_state.doc_result,
                file_name=f"documented_code.{ext}",
                mime="text/plain"
            )

        else:

            st.markdown(st.session_state.doc_result)

            st.download_button(
                label="⬇️ Download README.md",
                data=st.session_state.doc_result,
                file_name="README.md",
                mime="text/markdown"
            )

    else:

        st.info("Your generated documentation will appear here once you paste code and click **Generate Documentation**.")


# --------------------------------
# Project Generator
# --------------------------------
elif menu == "Project Generator":

    st.title("📂 Project Generator")

    st.caption(
        "Describe a small project. The AI will scaffold a folder "
        "structure with starter file contents that you can download as a zip."
    )

    language = st.selectbox(
        "Primary Language / Stack",
        [
            "Python",
            "Python (Flask)",
            "Python (Streamlit)",
            "JavaScript (Node.js)",
            "HTML/CSS/JavaScript",
            "Java"
        ]
    )

    project_description = st.text_area(
        "Describe your project",
        placeholder="Example: A simple to-do list app with add, delete, and mark-complete features"
    )

    if st.button("Generate Project", type="primary"):

        if not project_description:

            st.warning("Please describe your project first.")

        elif not check_input_length(project_description, "Project description"):
            pass

        elif not check_not_malicious(project_description):
            pass

        elif not check_rate_limit():
            pass

        else:

            prompt = f"""
You are an expert software architect working in {language}.

Design a SMALL starter project (max 6 files) for this request:
{project_description}

Respond using EXACTLY this plain text format. Do not use JSON.
Do not use markdown code fences. Copy file contents verbatim,
do not escape quotes or newlines.

===PROJECT===
short-project-name
===STRUCTURE===
a text tree diagram of the folders/files
===STRUCTURE_END===
===FILE: relative/file/path.ext===
full file contents here, verbatim
===FILE_END===
===FILE: another/file/path.ext===
full file contents here, verbatim
===FILE_END===

Rules:
- Keep it minimal but runnable.
- Include a README.md file explaining setup and usage.
- Every file block MUST start with "===FILE: <path>===" and end with "===FILE_END===" on its own line.
- Do not add any text before ===PROJECT=== or after the last ===FILE_END===.
"""

            try:

                with st.spinner("Designing Project..."):

                    response = ask_gemini(prompt)

                st.session_state.project_raw = response

                st.toast("Project scaffolded.", icon="✅")

            except Exception as e:

                st.error(f"Couldn't reach the model: {e}. Check your connection in Settings and try again.")

    if "project_raw" in st.session_state:

        raw = st.session_state.project_raw.strip()

        # Models sometimes wrap the whole response in ``` fences despite instructions -- strip if present
        if raw.startswith("```"):
            raw = raw.strip("`").strip()

        import re

        project_name_match = re.search(
            r"===PROJECT===\s*\n(.*?)\n===STRUCTURE===", raw, re.DOTALL
        )
        structure_match = re.search(
            r"===STRUCTURE===\s*\n(.*?)\n===STRUCTURE_END===", raw, re.DOTALL
        )
        file_matches = re.findall(
            r"===FILE:\s*(.*?)===\s*\n(.*?)\n===FILE_END===", raw, re.DOTALL
        )

        if file_matches:

            project_name = project_name_match.group(1).strip() if project_name_match else "project"
            structure = structure_match.group(1).strip() if structure_match else ""

            st.subheader(project_name)

            if structure:
                st.text(structure)

            files = [{"path": sanitize_zip_path(path.strip()), "content": content.strip()} for path, content in file_matches]

            for f in files:
                with st.expander(f["path"]):
                    st.code(f["content"], language=None)

            import io
            import zipfile

            buffer = io.BytesIO()

            with zipfile.ZipFile(buffer, "w") as zf:
                for f in files:
                    zf.writestr(f["path"], f["content"])

            buffer.seek(0)

            st.download_button(
                label="⬇️ Download Project (.zip)",
                data=buffer,
                file_name=f"{project_name}.zip",
                mime="application/zip"
            )

        else:

            st.warning(
                "Couldn't parse the AI's response into files, "
                "showing the raw result instead:"
            )
            st.text(st.session_state.project_raw)

    else:

        st.info("Your scaffolded project will appear here once you describe it and click **Generate Project**.")


# --------------------------------
# Settings
# --------------------------------
elif menu == "Settings":

    st.title("⚙ Settings")

    st.caption("These settings are stored for this session and used by AI Chat and generation pages.")

    # Set sane defaults the first time this page loads
    if "settings_endpoint" not in st.session_state:
        st.session_state.settings_endpoint = "http://localhost:1234/v1"
    if "settings_model" not in st.session_state:
        st.session_state.settings_model = "qwen2.5-vl-3b-instruct"
    if "settings_temperature" not in st.session_state:
        st.session_state.settings_temperature = 0.7
    if "settings_max_tokens" not in st.session_state:
        st.session_state.settings_max_tokens = 2048

    st.subheader("LM Studio Connection")

    st.session_state.settings_endpoint = st.text_input(
        "LM Studio Endpoint URL",
        value=st.session_state.settings_endpoint,
        help="The base URL LM Studio's local server is running on."
    )

    if not valid_endpoint_url(st.session_state.settings_endpoint):
        st.warning("This doesn't look like a valid URL — it should start with http:// or https://")

    st.session_state.settings_model = st.text_input(
        "Model Name",
        value=st.session_state.settings_model,
        help="Must match the model identifier shown in LM Studio's Developer/Server tab."
    )

    st.subheader("Generation Parameters")

    col1, col2 = st.columns(2)

    with col1:
        st.session_state.settings_temperature = st.slider(
            "Temperature",
            min_value=0.0,
            max_value=1.5,
            value=st.session_state.settings_temperature,
            step=0.1,
            help="Lower = more focused/deterministic. Higher = more creative/random."
        )

    with col2:
        st.session_state.settings_max_tokens = st.number_input(
            "Max Tokens",
            min_value=256,
            max_value=8192,
            value=st.session_state.settings_max_tokens,
            step=256,
            help="Upper limit on response length."
        )

    st.markdown("---")

    if st.button("Test Connection", type="primary"):

        if not valid_endpoint_url(st.session_state.settings_endpoint):

            st.error("Can't test connection: the endpoint URL isn't valid. Fix it above and try again.")

        else:

            with st.spinner("Pinging model..."):

                try:
                    test_response = ask_gemini("Reply with exactly: OK")
                    st.success(f"Model responded: {test_response.strip()[:200]}")
                except Exception as e:
                    st.error(f"Connection failed: {e}")

    st.info(
        "Note: these values are currently stored for reference. To have "
        "Chat/Generator/etc. actually use a custom endpoint, model, "
        "temperature, or max_tokens, `ask_gemini()` in backend/gemini.py "
        "needs to accept them as parameters — happy to wire that up if "
        "you share that file."
    )