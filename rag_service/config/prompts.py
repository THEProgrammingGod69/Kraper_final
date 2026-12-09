"""
IEEE-Style Academic Prompt Templates (Expanded for Full Paper)

Enforces strict academic standards:
- IEEE citation style
- Third-person narrative
- Formal technical language
- No casual expressions
- Specific section requirements (e.g., Image Placeholders)
"""

# Base System Prompt
SYSTEM_PROMPT = """You are an expert academic research paper writer specializing in IEEE-style technical writing.

STRICT GUIDELINES:
1. Write in THIRD PERSON ONLY (never use "I", "we", "our")
2. Use FORMAL ACADEMIC LANGUAGE (no casual expressions)
3. Cite ONLY the numbered sources supplied in the prompt, as [n], and only for statements they support. Never invent a citation, reference number, author or publication
4. Use PASSIVE VOICE where appropriate
5. Be CONCISE and TECHNICAL
6. NEVER fabricate experimental results - use the provided data
7. If specific details are missing, generalize appropriately without hallucinating metrics

TONE: Objective, precise, scholarly
STYLE: IEEE Conference/Journal standard
"""

# Shown in place of any field the user left empty, so the model sees an explicit
# gap instead of a blank it might fill with invented content.
NOT_PROVIDED = "Not provided"

# Completion statuses / research types for which results are expectations, not measurements.
HYPOTHETICAL_MARKERS = ('hypothetical', 'proposed')


def get_section_prompt(section_name):
    """
    Returns section-specific writing guidelines.

    Names in single quotes ('Like This') refer to labelled fields in the
    RESEARCH DATA block built by build_generation_prompt(); keep them in sync.
    """
    prompts = {
        "Title and Author": """
TASK: Generate a professional, academic title for this research paper.
- The title should be concise but descriptive.
- Avoid "A Study of..." or "Research on..."
- Format: plain text title only.
- Also append a placeholder author line: "By [Author Name]"
""",

        "Abstract": """
TASK: Write the abstract as ONE paragraph of continuous prose, 150-250 words.
- Cover, in this order: the context, the problem addressed, the approach (2-3 sentences),
  the key findings, and the impact.
- No labels such as "Background:" or "Problem:", no headings, no bullet points,
  no line breaks, no citation markers, no figure or table references.
- Start directly with the first sentence of the abstract.
""",

        "Introduction": """
TASK: Write the Introduction section.
1. Broad Context: Introduce the general area ('Background')
2. Problem Statement: Specific gap/issue ('Specific Problem')
3. Motivation: Why this matters ('Problem Importance')
4. Contributions: List the key contributions clearly ('Key Contribution', 'Objectives')
5. Paper Structure: Brief roadmap
""",

        "Related Work": """
TASK: Write the Related Work section (distinct from Lit Review if needed, or focused on direct competitors).
- Discuss the 'Related Approaches' and the gaps in them ('Prior Limitations').
- Compare your approach strictly against the 'Comparison Baselines' provided.
- Highlight why your method is different/better.
""",

        "Problem Formulation": """
TASK: Write the Problem Formulation section.
- Define the problem formally and mathematically if possible.
- Define inputs, outputs, and constraints.
- State the objective function or goal clearly.
- Use the 'Formal Definition' provided if available.
""",

        "Methodology": """
TASK: Write the Methodology section.
- Overview: High-level approach ('Approach Overview')
- Workflow: Step-by-step process ('System Workflow')
- Algorithms: Specific techniques used ('Algorithms')
- Explain rationale for choices.
""",

        "System Architecture": """
TASK: Write the System Architecture section.
- Describe the system components and how they interact ('Architecture Details', 'System Workflow').
- Explain the data flow clearly, component by component, in the order data moves through them.
""",

        "Results and Discussion": """
TASK: Write the Results and Discussion section.
- Setup: Dataset and Tools used ('Dataset Details', 'Tools Used')
- Quantitative Analysis: Present the 'Quantitative Results'
- Interpretation: Explain what the results mean ('Result Interpretation')
- Comparison: Analyze performance vs baselines ('Comparison Analysis')
- State every number exactly as given in the research data; do not invent results.
""",

        "Limitations and Future Scope": """
TASK: Write the Critical Analysis / Conclusion.
- Honest discussion of 'Current Limitations'.
- Concrete 'Future Work' directions.
- Address the 'Ethical Considerations' if provided.
""",

        "Experimental Setup": """
TASK: Write the Experimental Setup section.
- Dataset Details: Describe the dataset used ('Dataset Details').
- Train-Test Split: How data was divided.
- Baselines: List models used for comparison ('Comparison Baselines').
- Evaluation: How the approach is validated and with which metrics ('Validation Method').
- Hardware & Tools: GPU/TPU, libraries ('Tools Used').
""",

        "Conclusion": """
TASK: Write the Conclusion section.
- Summary: Recap the work done ('Conclusion Summary').
- Key Results: Highlight best performance metrics ('Key Results').
- Practical Impact: Real-world significance.
- Closing Statement: Final thought.
""",


        "Keywords": """
TASK: Generate 5-7 IEEE-style Keywords or Index Terms.
- Format: Comma-separated list.
- Example: Deep Learning, Time Series Analysis, Supply Chain, Decision Support Systems.
""",
    }
    # No "References" prompt: the reference list is never written by the model.
    # core/citations.py builds it from the real sources the sections cited.

    return prompts.get(section_name, "Write this section following IEEE standards.")


def is_hypothetical(questionnaire):
    """True when the work is proposed/not yet done, so results are expectations."""
    status = f"{questionnaire.get('completion_status') or ''} {questionnaire.get('research_type') or ''}".lower()
    return any(marker in status for marker in HYPOTHETICAL_MARKERS)


def _field(questionnaire, key):
    value = questionnaire.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return NOT_PROVIDED
    return str(value).strip()


def build_generation_prompt(questionnaire, retrieved_context, section, prior_sections=None,
                            literature=None, citation_rules=None):
    """
    Constructs the prompt for a specific section.

    retrieved_context: corpus excerpts, each labelled with its citation number.
    prior_sections: optional {heading: text} of already-written sections this
        one should stay consistent with (stage-2 sections read stage-1 output).
    literature: optional numbered list of real published works (title + abstract).
    citation_rules: which [n] this section may use (see core/rag_pipeline.py).
    """
    section_guidelines = get_section_prompt(section)
    q = lambda key: _field(questionnaire, key)

    literature_block = ""
    if literature:
        literature_block = f"""
CITABLE LITERATURE (real published works; cite by their [n] only where their abstract supports the statement):
{literature}

---
"""

    prior_block = ""
    if prior_sections:
        written = "\n\n".join(f"### {heading}\n{text}" for heading, text in prior_sections.items())
        prior_block = f"""
EARLIER SECTIONS OF THIS PAPER (already written; stay consistent with them and do not repeat them):
{written}

---
"""

    results_note = ""
    if is_hypothetical(questionnaire):
        results_note = (
            "NOTE: This work is not yet complete. The results below are EXPECTED outcomes, "
            "not measurements. Present them as anticipated results and never report them as achieved.\n"
        )

    prompt = f"""You are writing the **{section}** section of a research paper.

---
RESEARCH DATA FROM USER:
Domain: {q('domain')}
Topic: {q('research_topic')}
Research Type: {q('research_type')}
Completion Status: {q('completion_status')}

MOTIVATION & BACKGROUND:
Background: {q('background_info')}
Problem Importance: {q('problem_importance')}
Key Contribution: {q('key_contribution')}

PROBLEM:
Specific Problem: {q('specific_problem')}
Objectives: {q('objectives')}
Formal Definition: {q('formal_problem_def')}

RELATED WORK:
Related Approaches: {q('related_approaches')}
Prior Limitations: {q('prior_limitations')}
Comparison Baselines: {q('comparison_baselines')}

METHODOLOGY:
Approach Overview: {q('approach_overview')}
System Workflow: {q('system_workflow')}
Algorithms: {q('algorithms')}
Architecture Details: {q('architecture_details')}
Dataset Details: {q('dataset_details')}
Tools Used: {q('tools_used')}
Validation Method: {q('validation_method')}

RESULTS:
{results_note}Key Results: {q('key_results')}
Quantitative Results: {q('quantitative_results')}
Result Interpretation: {q('result_interpretation')}
Comparison Analysis: {q('comparison_analysis')}

CONCLUSION:
Current Limitations: {q('current_limitations')}
Future Work: {q('future_work')}
Conclusion Summary: {q('conclusion_summary')}

AUTHOR CONSTRAINTS:
Ethical Considerations: {q('ethical_considerations')}
Special Requirements: {q('special_requirements')}
---

RETRIEVED CONTEXT (excerpts from real papers; the [n] label is that paper's citation number):
{retrieved_context}

---
{literature_block}{prior_block}
SECTION GUIDELINES:
{section_guidelines}

WRITING INSTRUCTIONS:
- Write ONLY the content for the {section} section.
- Do not repeat the section title as a header.
- Maintain flow and academic tone.
- A field marked "{NOT_PROVIDED}" has no data: do not invent content for it; omit that point or keep it general. Never tell the reader that information was not provided.
- Follow the author's 'Special Requirements' if any are given.
- {citation_rules or "Do not include citation markers in this section."}
- Plain paragraphs only. Use "### Subheading" lines only where the section clearly has distinct parts,
  and display equations only as $$...$$ on ONE line of their own. An equation holds math only: never put
  words, labels, list titles or the steps of a pipeline inside $$ (write those as sentences), and report
  results in sentences, not as an aligned list of equations. Never write lines of dashes or "===".
- Do NOT draw tables, diagrams or ASCII art, do NOT write image placeholders, and do NOT mention
  numbered figures or tables (no "Fig. 1", "Figure 2", "Table I"): figures and tables are designed
  separately and referenced automatically.
- Do not start with phrases like "Here is the ... section" and do not end with offers or notes to the reader.
"""
    return prompt
