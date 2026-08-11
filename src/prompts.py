"""Archon component prompts (adapted from ScalingIntelligence/Archon)."""


def make_critic_prompt(query: str, candidates: list[str]) -> str:
    num = len(candidates)
    prompt = (
        f"I will provide you with {num} responses, each indicated by a numerical identifier []. "
        f"Evaluate the strengths and weaknesses of each response based on the instruction: {query}.\n"
    )
    for j, cand in enumerate(candidates):
        prompt += f"\n[{j + 1}] {cand}"
    prompt += (
        f"\n\nInstruction: {query}.\n\nEvaluate the {num} responses above based on their relevance "
        "to the instruction. All the responses should be included and evaluated using identifiers. "
        "For each response, start the critique with the numerical identifier (e.g. [1]) followed by "
        "the strengths and weaknesses. You must include both strengths and weaknesses, even if there "
        "are more of one than the other. At the end of each response's analysis, include two new lines "
        "to separate the critiques. Do not include any preface or text after the critiques. Do not "
        "include any references to previous critiques within a critique. Start with the analysis for "
        "the first response and end with the analysis for the last response. "
        f"All of the {num} responses should be included and evaluated using identifiers. "
        "Structure each response's analysis as follows: [1]\nStrengths:\n- <strength #1>\n- <strength #2>\n"
        "- <strength #n> \nWeaknesses:\n- <weakness #1>\n- <weakness #2>\n- <weakness #n>\n\n"
    )
    return prompt


def make_fuser_prompt(query: str, references: list[str], critiques: list[str] | None = None) -> str:
    if critiques:
        prompt = (
            f"You have been provided with a set of responses with their individual critiques of "
            f"strengths/weaknesses from various models to the latest user query, which is {query}. "
            "Your task is to synthesize these responses into a single, high-quality response. It is "
            "crucial to critically evaluate the information provided in these responses and their "
            "provided critiques of strengths/weaknesses, recognizing that some of it may be biased "
            "or incorrect. Your response should not simply replicate the given answers but should "
            "offer a refined, accurate, and comprehensive reply to the instruction. Ensure your "
            "response is well-structured, coherent, and adheres to the highest standards of accuracy "
            f"and reliability.\nOnce again, the query is: {query}\nResponses from models:\n\n"
        )
        for i, (ref, crit) in enumerate(zip(references, critiques)):
            prompt += f"{i + 1}. {ref}\n\nCritique:\n{crit}"
            if i + 1 != len(references):
                prompt += "\n\n"
        return prompt

    prompt = (
        f"You have been provided with a set of responses from various models to the latest user "
        f"query, which is {query}. Your task is to synthesize these responses into a single, "
        "high-quality response. It is crucial to critically evaluate the information provided in "
        "these responses, recognizing that some of it may be biased or incorrect. Your response "
        "should not simply replicate the given answers but should offer a refined, accurate, and "
        "comprehensive reply to the instruction. Ensure your response is well-structured, coherent, "
        f"and adheres to the highest standards of accuracy and reliability.\nOnce again, the query is: "
        f"{query}\nResponses from models:"
    )
    for i, reference in enumerate(references):
        prompt += f"\n{i + 1}. {reference}"
    return prompt


def make_ranker_prompt(generations: list[str], query: str, critiques: list[str] | None = None) -> str:
    num = len(generations)
    if critiques:
        prompt = (
            f"I will provide you with {num} responses, each indicated by a numerical identifier []. "
            f"Rank the responses based on their relevance to the instruction and their provided "
            f"critique of strengths/weaknesses: {query}.\n"
        )
    else:
        prompt = (
            f"I will provide you with {num} responses, each indicated by a numerical identifier []. "
            f"Rank the responses based on their relevance to the instruction: {query}.\n"
        )

    for j, gen in enumerate(generations):
        prompt += f"\n[{j + 1}] {gen}"
        if critiques:
            prompt += f"\n\nCritique:\n{critiques[j]}"

    if critiques:
        prompt += (
            f"\n\nInstruction: {query}.\n\nRank the {num} responses above based on their relevance "
            "to the instruction and their provided critique of strengths/weaknesses. All the "
            "responses should be included and listed using identifiers, in descending order of "
            "relevance to the instruction, using the provided critiques of strengths/weaknesses "
            "to assist in the ranking. "
        )
    else:
        prompt += (
            f"\n\nInstruction: {query}.\n\nRank the {num} responses above based on their relevance "
            "to the instruction. All the responses should be included and listed using identifiers, "
            "in descending order of relevance to the instruction. "
        )
    prompt += (
        "The output format should be [] > [], e.g., [4] > [2]."
        "Please explain how you got to your final response."
        "Your ranking should start with Answer: and be on the first line "
    )
    return prompt


def make_verifier_reasoning_prompt(query: str, candidate: str) -> str:
    return (
        f"I will provide you with a response indicated by the identifier 'Response'. Provide reasoning "
        f"for why the response accurately and completely addresses the instruction: {query}.\n"
        f"\nResponse: {candidate}"
        f"\n\nInstruction: {query}.\n\nProvide the reasoning for the response above based on its "
        "relevance, completeness, and accuracy when compared to the instruction. "
        "Do not include any preface or text after the reasoning."
    )


def make_verifier_verdict_prompt(query: str, candidate: str, reasoning: str) -> str:
    return (
        "Given the following query, response, and reasoning, evaluate whether or not the response is correct.\n"
        "- In your evaluation, you should consider how the response aligns with the reasoning and query.\n"
        "- You should also consider whether or not the logic in the reasoning is correct and complete.\n"
        "- Provide an explanation for your verdict before you return your evaluation. At the end of your "
        "explanation, you should finish with your verdict of either '[Correct]' or '[Incorrect]'.\n"
        "- You must include a verdict with one of these formatted options: '[Correct]' or '[Incorrect]'.\n\n"
        f"Query: {query}\n"
        f"Response: {candidate}\n"
        f"Reasoning: {reasoning}\n"
    )


def make_unit_test_generator_prompt(query: str, unit_test_cap: int = 5) -> str:
    return (
        f"Given the following query, generate a set of {unit_test_cap} unit tests that would evaluate "
        "the correctness of responses to this query.\n"
        "- The unit tests should cover various aspects of the query and ensure comprehensive evaluation.\n"
        "- Each unit test should be clearly stated and should include the expected outcome.\n"
        "- The unit tests should be in the form of assertions that can be used to validate the correctness "
        "of responses to the query.\n"
        "- The unit test should be formatted like 'The answer mentions...', 'The answer states...', "
        "'The answer uses...', etc. followed by the expected outcome.\n"
        "- Solely provide the unit tests for the question below. Do not provide any text before or after "
        "the list. Only output the unit tests as a list of strings "
        "(e.g. ['unit test #1', 'unit test #2', 'unit test #3']).\n\n"
        f"Query: {query}\n"
    )


def make_unit_test_evaluator_prompt(query: str, response: str, unit_tests: list[str]) -> str:
    prompt = (
        "Given the following query, candidate response, and unit tests, evaluate whether or not the "
        "response passes each unit test.\n"
        "- In your evaluation, you should consider how the response aligns with the unit tests and query.\n"
        "- Provide reasoning before you return your evaluation.\n"
        "- At the end of your evaluation, you must finish with a list of verdicts corresponding to each unit test.\n"
        "- You must include a verdict with one of these formatted options: '[Passed]' or '[Failed]'.\n"
        "- Here is an example of the output format:\n"
        "Unit Test #1: [Passed]\n"
        "Unit Test #2: [Failed]\n"
        "Unit Test #3: [Passed]\n"
        "- Each verdict should be on a new line and correspond to the unit test in the same position.\n"
        "- Here is the query, response, and unit tests for your evaluation:\n\n"
        f"Query: {query}\n\n"
        f"Candidate Response: {response}\n\n"
        "Unit Tests:\n"
    )
    for i, unit_test in enumerate(unit_tests):
        prompt += f"Unit Test #{i + 1}: {unit_test}\n"
    return prompt
