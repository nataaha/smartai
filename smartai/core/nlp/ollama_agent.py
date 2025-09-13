import os
from typing import Any, Optional
from smartai.connection.drupal.models import ContentType, DrupalContent
from smartai.core.dependencies import get_drupal_manager
from smartai.core.nlp.nlp_query_agent import LocalLLMDatabaseAgent
from smartai.core.utils.helpers import parse_response, tuples_to_dicts
from starlette.responses import StreamingResponse

from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import OllamaLLM
from langchain_core.output_parsers import StrOutputParser, JsonOutputParser
from dotenv import load_dotenv
from langchain_core.rate_limiters import InMemoryRateLimiter

load_dotenv()
ollama_server_url = os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

rate_limiter = InMemoryRateLimiter(
    requests_per_second=0.1,  # 1 request every 10 seconds
    check_every_n_seconds=0.1,  # Check every 100ms
    max_bucket_size=10,  # Max burst size
)

def ollama_agent(topic: str):
    from markdown import markdown
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are a helpful AI that writes blog posts on public health topics and limit it to 1000."),
        ("user", "Write a blog post about {topic}. Suggest a title for the blog post that is relevant to the topic "
                 "and limit it to 100 characters.")
    ])

    model = OllamaLLM(
        model="deepseek-r1:1.5b",
        temperature=0.7,
        base_url=ollama_server_url,
        # format=json
    )

    chain = prompt | model | StrOutputParser()

    try:
        response = chain.invoke({"topic": topic})
        parsed_response = parse_response(response)
        html_content = markdown(parsed_response)
        article = DrupalContent(title=topic, body=html_content, type=ContentType.ARTICLE)
        drupal_manager = get_drupal_manager()
        session_info = drupal_manager.login()
        if session_info:
            new_content = drupal_manager.create_content(session_info, article)
            if new_content:
                return {"message": "Content created successfully", "content": new_content}
            else:
                return {"message": "Agent failed to create content"}
        else:
            return {"message": "Agent failed to login"}

    except Exception as e:
        print(f"Error parsing JSON: {e}")
        return None


def ollama_agent_stream(topic: str):
    from fastapi.responses import StreamingResponse
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are a helpful AI that writes blog posts on public health topics. Your responses should be "
                   "concise and limited to 1000 words. Do not use <think> tags or include any internal reasoning or "
                   "thinking process in your response. Only provide the final output in the following "
                   "format:\n\n---\n[Your blog post here]\n---"),
        ("user", "Write a blog post about {topic}."),
    ])

    model = OllamaLLM(
        model="deepseek-r1:1.5b",
        temperature=0.7,
        base_url=ollama_server_url,
        stream=True
    )

    chain = prompt | model | StrOutputParser()

    def stream_response():
        try:
            for chunk in chain.stream({"topic": topic}):  # Use `.stream()` for incremental output
                yield chunk  # Yield each chunk of the response
        except Exception as e:
            yield f"Error: {e}"

    return StreamingResponse(stream_response(), media_type="text/plain")


def ollama_tell_me(prompt: str, original_query: str, search_results: list[str], max_words: int = 1000):
    context = "Use this provided context ONLY to answer any questions:\n" + "\n".join(search_results)
    # prompt = "You are a helpful AI that generates visualizations and reports on health data. If the user asks for a chart, return an echarts json response."
    #                "IMPORTANT DATA PERIOD DISCLAIMER: If the available data does not match the requested time period, "
    #                "you MUST prominently highlight this discrepancy at the beginning of your response. "
    #                "Clearly state the actual data period being used and explain that no data is available for the requested period.\n\n"
    #                "Guidelines for data handling:\n"
    #                "1. Always verify the data period in the context\n"
    #                "2. Compare the context data period with the query's requested period\n"
    #                "3. If there's a mismatch, provide a clear explanation BEFORE presenting any analysis\n"
    #                "4. Offer potential next steps or recommendations for obtaining the correct data\n\n"
    #                "Your response should:\n"
    #                "- Clearly indicate the actual data period\n"
    #                "- Explain the data availability limitation\n"
    #                "- Provide insights based on the available data\n"
    #                "- Suggest how to obtain the requested data\n\n"
    #                "Do not use <think> tags or include any internal reasoning process."

    prompt = ChatPromptTemplate.from_messages([
        ("system", prompt),
        ("user", f"{context}\n\nBased on the above data, please answer: {{original_query}}"),
    ])

    model = OllamaLLM(
        model="qwen2.5-coder:3b",
        temperature=0.7,
        base_url=ollama_server_url,
        stream=True
    )

    chain = prompt | model | StrOutputParser()

    def stream_response():
        try:
            # Prepare topics as a comma-separated string
            topics_list = ", ".join(search_results)

            # Stream the response
            for chunk in chain.stream({
                "original_query": original_query,
                # "context": context,
                # "max_words": max_words
            }):
                yield chunk
        except Exception as e:
            yield f"Error: {e}"

    # Return StreamingResponse
    return StreamingResponse(stream_response(), media_type="text/plain")
