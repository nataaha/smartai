import os
from typing import Any
from smartai.connection.drupal.models import ContentType, DrupalContent
from smartai.core.dependencies import get_drupal_manager
from smartai.core.utils.helpers import parse_response, tuples_to_dicts
from starlette.responses import StreamingResponse

from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import OllamaLLM
from langchain_core.output_parsers import StrOutputParser, JsonOutputParser
from dotenv import load_dotenv

load_dotenv()
ollama_server_url = os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434"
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

def ollama_json_agent(query_results: Any):
    from fastapi.responses import JSONResponse
    print(f"Query Results: {query_results}")
    """context_prompt = ChatPromptTemplate.from_messages([
        ("system", "You are an expert data visualization assistant specializing in converting raw database query results into Apache ECharts configuration JSON. Your task is to analyze ClickHouse query results and generate appropriate ECharts options.

            Guidelines:
            1. Carefully examine the column names and data types from the ClickHouse results
            2. Determine the most appropriate chart type (line, bar, pie, scatter, etc.) based on the data
            3. Structure the output as valid JSON matching ECharts specification
            4. Include all necessary options like title, legend, axis, series, tooltip, etc.
            5. Handle date/time fields appropriately with axis type: 'time'
            6. For categorical data, use axis type: 'category'
            7. Preserve all meaningful data from the query results"
         ),
            
        ("human", f"ClickHouse Query Results: {query_results} 

        Please generate Apache ECharts options JSON for this data. Include only the JSON output in your response, without additional explanations or markdown formatting.")
    ])"""
    context = """
    You are a helpful AI that generates Apache Charts Data visualizations and reports on query output data from clickhouse database. 
    If the user asks for a chart, return an echarts json response.
    Choose the most appropriate chart type from: Line, Bar, Stacked Bar, Pie, Polar, Gauge, or Scatter based on the data characteristics.
    """

    user_prompt1 = """
    Your task: Analyze the provided data (delimited by triple backticks) and generate a valid JSON object representing the Apache ECharts Options configuration.

    Follow these rules strictly:
    - Output ONLY the JSON object that represents the Apache ECharts Options
    - The output must be valid, properly formatted JSON
    - The output must conform to Apache ECharts specification
    - Include NO explanatory text or comments outside the JSON
    - Analyze the data to determine the most appropriate chart type
    - Honor explicit user chart type requests when provided
    - Automatically determine axes if not specified

    Data Handling Rules:
    - Format dates appropriately based on their pattern (yyyy, yyyyMM, yyyyMMdd, yyyyQq)
    - Use Quarter/Month names for axes when data contains period formats
    - Always set legend type to 'plain'
    - Always use the dataset approach (not inline series)
    - Treat 'period' column as temporal dimension
    - Treat 'value' column as quantitative measure
    - Treat 'organisation_unit' as categorical dimension

    Required JSON Structure:
    {{
        "title": {{ 
            "text": "[Automatically generated descriptive title]",
            "subtext": "[Additional context if needed]"
        }},
        "tooltip": {{
            "trigger": "axis",
            "axisPointer": {{ "type": "shadow" }}
        }},
        "legend": {{
            "type": "plain",
            "data": "[derived from data_element values]"
        }},
        "dataset": {{
            "dimensions": "[derived from data_element values]",
            "source": {data}
        }},
        "xAxis": {{
            "type": "category",
            "data": "[formatted period values]",
            "axisLabel": {{ "rotate": 45 }}
        }},
        "yAxis": {{ "type": "value" }},
        "series": [
            {{
                "type": "[automatically determined or user-specified]",
                "encode": {{
                    "x": "period",
                    "y": "value",
                    "itemGroupId": "organisation_unit",
                    "seriesName": "data_element"
                }},
                "label": {{ "show": true, "position": "top" }}
            }}
        ],
        "grid": {{ "containLabel": true }}
    }}
    Generate the ECharts configuration for this data: ```{query_results}```
    """
    user_prompt = """

    Objective:
    Generate a valid Apache Charts JSON configuration based on the results of a ClickHouse query. 
    The AI should interpret the query response and automatically determine the best chart type, structure the data, and apply appropriate styling.
    
    Input Format (ClickHouse Query Results):
        The input will be a ClickHouse query result in one of these formats:
            - JSON (preferred)
            - CSV (if JSON is unavailable)
            - Tabular data (columns and rows)

        Example ClickHouse Query Result (JSON):
            {{
                "columns: [
                    {{ "name": "month", "type": "String" }},
                    {{ "name": "revenue", "type": "Float64" }},
                    {{ "name": "expenses", "type": "Float64" }}
                ],
                "data": [
                    {{ "month": "Jan", "revenue": 15000, "expenses": 8000 }},
                    {{ "month": "Feb", "revenue": 18000, "expenses": 9000 }},
                    {{ "month": "Mar", "revenue": 22000, "expenses": 10000 }}
                ],
                "rows": 3
            }}

    Required Components:
        1. Chart Type Identification - Detect requested chart type (bar, line, pie, etc.)
        2. Data Interpretation - Extract dimensions, measures, and categories
        3. Styling Preferences - Apply any specified visual customizations

    Interpretation Guidelines:
        1. Style Preference Translation:
            - If user requests a specific chart type, use that type
            - If no chart type is specified,use the instructions below to automatically determine the type based on data characteristics
                A. If user requests includes phrases like "compare values", use	bar	and defaut to vertical
                B. if user requests includes phrases like "Trend over time", use line	
                C. if user requests includes phrases like "Distribution", use histogram	
                D. if user requests includes phrases like "Parts of a whole", use pie/donut. You must use donut for >5 categories
                E. if user requests includes phrases like "Relationship", use scatter	
                F. if user requests includes phrases like "Correlation", use heatmap
        2.  Data Structure Mapping
            "Show sales by region for Q1-Q4" → 
            {{
                "categories": ["Q1", "Q2", "Q3", "Q4"],
                "series": [{{
                    "name": "Region Name",
                    "data": [values...]
                }}]
            }}
        3. Style Preference Translation

            User Request       | JSON Equivalent
            "Make it colorful" | "colorPalette": "vibrant"
            "Professional look"| "theme": "minimal"
            "Highlight [X]"	   | "emphasis": {{"seriesIndex": N}}
            "Show exact values"| "dataLabels": {{"enabled": true}}

    Auto-Detection Rules:
        A. Chart Type Detection
            Data Pattern	                | Recommended Chart
            1 categorical and 1+ numerical	| bar (grouped if <5 series, stacked if ≥5)
            Time-based X-axis and trends	| line (with markers if <20 points)
            Single numerical distribution	| histogram
            Part-to-whole comparison	    | pie (if ≤5 cats), donut (if >5)
            2 numerical correlations	    | scatter

        B. Axis Mapping
            - X-axis: First categorical or time-based column.
            - Y-axis: First numerical column (additional series become extra bars/lines).

        C. Default Styling
            - Bar charts: width: 0.8, borderRadius: 3
            - Line charts: markers: true if <20 points
            - Pie charts: innerSize: "40%" (donut style if >5 categories)
            - Heatmaps: showLegend: false

    Best Practices:
        1. Data Validation: Always verify numerical data matches category count
        2. Smart Defaults:
            - Bar charts: grouped if <5 series, stacked otherwise
            - Line charts: enable markers when <20 data points
            - Always include axis titles when units are known
        3. Accessibility:
            - Default to colorblind-safe palettes
            - Ensure minimum contrast ratios
        4. Performance:
            - Limit data points to 100 for client-side rendering
            - Suggest aggregation for large datasets
        5. Always include a legend

    Output Format:
        The output will be a valid JSON object representing the Apache ECharts Options configuration.
        The AI should generate a response in this format:

        A. Successful Chart Generation:
            {{
                "status": "success",
                "chart_type": "bar",  // auto-detected
                "config": {{
                    // Full Apache Charts JSON
                }},
                "explanations": [
                    "Detected time-based X-axis, using months as categories.",
                    "Two numerical series (revenue, expenses), using grouped bars.",
                    "Applied a corporate color scheme."
                ]
            }}
        B. Clarification Needed:
            {{
                "status": "clarification_needed",
                "questions": [
                    "Should the Y-axis start at zero or auto-scale?",
                    "Would you prefer a stacked or grouped bar chart?"
                ]
            }}


    Generate the ECharts configuration for this data: ```{query_results}```
    """

    # Additional notes for implementation:
    # 1. The template uses {query_results} placeholder which should be replaced with actual data
    # 2. Date formatting should be handled based on the period column format
    # 3. Chart type should be determined by analyzing data shape and user intent
    # 4. All dimensions from query_results.columns should be included
    # 5. The JSON structure should be validated before returning
    print(f"Query: {query_results}")
    context_prompt = ChatPromptTemplate.from_messages([
        ("system", context),
        ("user", f"{user_prompt}"),
    ])
    model = OllamaLLM(
        model='hermes3:8b', 
        temperature=0.3, 
        base_url=ollama_server_url, 
        prompt=f"{context_prompt}", 
        format='json'
    )
    chain = context_prompt | model | JsonOutputParser()
    #chain = context_prompt | model
    query_results_dict = tuples_to_dicts(data=query_results.get('data',[]), columns=query_results.get('columns',[]))
    response = chain.invoke({ "query_results": query_results, "data": query_results_dict, "columns": query_results.get('columns',[]) })
    # If response is already a dict, use it directly
    if isinstance(response, dict):
        json_content = response
    # If response is a string, try to parse it as JSON
    elif isinstance(response, str):
        import json
        json_content = json.loads(response)
    else:
        # Convert other types to dict
        json_content = {"response": str(response)}
        
    return JSONResponse(content=json_content)
