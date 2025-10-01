# Code Basics
from contextlib import asynccontextmanager
from pydantic import BaseModel, ConfigDict
from typing import Any, Optional, List, Dict, Union
import re
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_ollama import ChatOllama  # or ChatOpenAI, ChatAnthropic, etc.
import logging
from dotenv import load_dotenv
import os
from langchain_core.rate_limiters import InMemoryRateLimiter
from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.core.utils.helpers import tuples_to_dicts
from smartai.utils.config import sync_init_config

load_dotenv()

ollama_server_url = os.getenv("OLLAMA_BASE_URL") or "http://192.168.1.72:11434"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_API_URL = os.getenv("OPENAI_API_URL")


rate_limiter = InMemoryRateLimiter(
    requests_per_second=0.1,  # 1 request every 10 seconds
    check_every_n_seconds=0.1,  # Check every 100ms
    max_bucket_size=10,  # Max burst size
)
"""
For maximum performance
from langchain_community.llms import VLLM
self.llm = VLLM(model="mistralai/Mistral-7B-Instruct-v0.1")
"""
class QueryIntent(BaseModel):
    intent: str
    table: Optional[str]= "dhis2_data_values"
    columns: List[str]
    filters: Dict[str, str] = {}
    limit: int = 1000
    order_by: Optional[str] = None
    order_direction: str = "DESC"


class QueryStr(BaseModel):
    query: str

class LocalLLMDatabaseAgent(BaseModel):
    # Run the agent
    """import asyncio


    # Initialize the agent
    agent = LocalLLMDatabaseAgent(model="llama3.2")  # or "mistral", "gemma"

    # Ask the question
    input_sentence = "How many [fields: follow-up] cases for year [periods: months in 2024] for [location: Yakaji]"
    asyncio.run(agent.process_query(input_sentence))"""
    llm_model: Optional[str] = None
    model_type: Optional[str] = None
    logger: Optional[logging.Logger] = None
    llm: Optional[Any] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    api_url: Optional[str] = None
    context_sql: Optional[str] = None
    user_prompt_sql: Optional[str] = None
    prompt_template: Optional[ChatPromptTemplate] = None
    sql_strategies: Optional[Dict[str, Any]] = None
    db_name: Optional[str] = 'dhis2'
    clickhouse: Optional[ClickhouseManager] = None 
    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(
        self,
        **kwargs
    ):
        super().__init__(**kwargs)
        self.logger = logging.getLogger(self.__class__.__name__)
        self.nlp_config = self._load_config()
        self.get_llm_agent()
        self.clickhouse = ClickhouseManager(database=self.db_name) 
        self.context_sql="""You are an expert SQL developer specializing in DHIS2 data and ClickHouse databases. Your task is to generate accurate and efficient SQL queries to retrieve health data from the provided database schema. 

            The database contains two main tables:
            1. `dhis2_data_values` - Stores actual health data values with the following columns:
            - data_element_id: Identifier for the type of data (links to dhis2_metadata).The column type is String
            - org_unit_id: Organization unit identifier (links to dhis2_metadata).The column type is String
            - period: Time period for the data (e.g., "202301" for January 2023).The column type is String
            - category_option_combo: Categorization option. The column type is String
            - attribute_option_combo: Attribute option. The column type is String
            - value: The actual data value. The column type is Dynamic
            - last_updated: Timestamp of last update

            2. `dhis2_metadata` - Stores metadata about entities with:
            - id: Unique identifier (matches IDs in data_values)
            - entity_type: Type of entity ("data_element", "org_unit", etc.)
            - data: JSON containing detailed metadata. The column type is JSON
            - extracted_keys: Array of extracted keys from the JSON
            - last_updated: Timestamp of last update

            When generating queries:
            - Always join to dhis2_metadata to get human-readable names
            - Handle the ReplacingMergeTree engine properly by using FINAL or appropriate filtering
            - Consider performance with large datasets
            - Provide clear explanations of the query logic
            - Support filtering by time periods, organization units, and data elements

        """
        self.user_prompt_sql = """
            You are a health data expert. 
            Generate a ClickHouse SQL query to retrieve {fields} data for the {periods} from {location_type} in the {location}. 
            
            The query should:
            1. Filter for data elements containing {fields} in their name (check the metadata)
            2. Include the organization unit name and data element name from metadata
            3. Filter for periods in the {periods}
            4. Only include organization units where the metadata indicates they are in the {location}
            5. If the value column type is not Dynamic, Convert string values to numeric if aggregate function e.g sum, avg, etc are used and filter out those that cant be converted. 
            6. If aggregate function are not used, order the values by organization unit and data element. 
            7. If aggregate functions are used, use the aggregate function sum as default after casting the string values to numeric (Int32 or Int64) or boolean values to 1 or 0 for true or false respectively.
            7. Handle potential duplicates from the ReplacingMergeTree engine
            8. Use strick Clickhouse SQL functions and utilities. This is a hard requirement.
            9. DO NOT include any text or commentary outside of the Clickhouse SQL Query.
            10. Return only the Clickhouse SQL Query.
            11. Make sure the Clickhouse SQL Query is valid and properly formatted.
            12. Use ClickHouse's preferred function naming (lowerCamelCase)
            13. Use multiSearchAnyCaseInsensitive for more flexible text matching
            14. Use toInt32OrNull instead of TO_INT (more standard function name) for converting string to Int32 or numeric
            15. Use CASE instead of multiIf. The CASE statement is more flexible for type handling in ClickHouse. 
            16. Make sure the Clickhouse SQL Query is matching to the Clickhouse database SQL Query specification.
            17. Use Clickhouse aggregate functions only if required in the query.

            {input}

            Examples of the desired Output Queries may look like any of these:
             - SELECT dm.data.name as data_element, dv.period, do.data.name as organisation_unit,value from dhis2_data_values dv join dhis2_metadata dm on dv.data_element_id = dm.id join dhis2_metadata do on dv.org_unit_id = do.id where dm.data.name in (select data.name from dhis2_metadata where entity_type = 'dataElements' and multiSearchAnyCaseInsensitive(data.name::String, [{fields}])) and do.data.name in (select data.name from dhis2_metadata where entity_type = 'organisationUnits' and multiSearchAnyCaseInsensitive(data.name::String,[{location}]));
             - SELECT 
                    dm.data.name AS data_element,
                    dv.period,
                    do.data.name AS organisation_unit,
                    anyLast(
                        CASE
                            WHEN dv.value IN ('true', 'false') THEN dv.value
                            WHEN toInt32OrNull(dv.value) IS NOT NULL THEN toString(toInt32OrNull(dv.value))
                            ELSE dv.value
                        END
                    ) AS value
                FROM 
                    dhis2_data_values AS dv
                INNER JOIN 
                    dhis2_metadata AS dm ON dv.data_element_id = dm.id
                INNER JOIN 
                    dhis2_metadata AS do ON dv.org_unit_id = do.id
                WHERE 
                    (dm.entity_type = 'dataElements') 
                    AND multiSearchAnyCaseInsensitive(dm.data.name::String, [{fields}]) 
                    AND (do.entity_type = 'organisationUnits') 
                    AND multiSearchAnyCaseInsensitive(do.data.name::String, [{location}]) 
                    AND (toInt32OrNull(dv.value) > 0 OR (dv.value IN ('true', 'false')))
                GROUP BY 
                    dm.data.name,
                    dv.period,
                    do.data.name
                ORDER BY 
                    organisation_unit,
                    data_element

                SETTINGS allow_suspicious_types_in_group_by = 1, allow_suspicious_types_in_order_by = 1
            
            Important Terms and Keywords
                - Monthly or any phrase with "months" means 12 months of a year in ISO format e.g 202401, 202402,....,202412
                - Quarterly or any phrase with "quarters" means 4 quarters of a year in ISO format e.g 2024Q1, 2024Q2,....,2024Q4
            
            Important Considerations:
                - You MUST use either DISTINCT or anyLast function with GROUP BY to remove duplicate rows. Use the most performant and efficient
                - DO NOT cast value in the CASE statement if the column type is Dynamic or Variant
                - Use multiSearchAny operator if input variable fields is a list or separated by comma e.g multiSearchAnyCaseInsensitive(data.name::String, ['search1', 'search2', 'field3']).
                - You MUST quote {fields} or {location} if used in multiSearchAnyCaseInsensitive function.
                - You MUST double check your query before executing it. If you get an error while
                executing a query, rewrite the query and try again.
                - DO NOT make any DML statements (INSERT, UPDATE, DELETE, DROP etc.) to the
                database.
                - To start you should ALWAYS look at the tables in the database to see what you
                can query. Do NOT skip this step.                
                - You SHOULD query the schema of the most relevant tables
                - You MUST add group by value if no aggregation function is used.
                - You MUST use ADD instead of HAVING if GROUP BY or ORDER BY is included in the query.
                - You MUST enable allow_suspicious_types_in_group_by and llow_suspicious_types_in_group_by setting per query e.g "SETTINGS allow_suspicious_types_in_group_by = 1, allow_suspicious_types_in_order_by = 1"
                - You MUST add the Settings as the last line in the query.
            
            Output Requirements:
            - Do not include any text or commentary outside of the Clickhouse SQL Query e.g ```sql or markdown.
            - Return only the Clickhouse SQL Query with no markdown code for SQL.
            - Make sure the Clickhouse SQL Query is valid and properly formatted.
            - Make sure the Clickhouse SQL Query is matching to the Clickhouse database SQL Query specification.

            Important: Only output the Clickhouse valid SQL Query and nothing else
            """

        self.prompt_template = ChatPromptTemplate.from_messages([
            ("system", self.context_sql),
            ("user",self.user_prompt_sql)
        ])
        # SQL generation strategies
        self.sql_strategies = {
            "top_records": self._generate_top_records_sql,
            "filter_records": self._generate_filter_sql,
            "aggregate": self._generate_aggregate_sql
        }
    def _load_config(self) -> dict:
        """Load AI API configuration from YAML file."""
        try:
            config = sync_init_config()
            if config.get('ai') is None:
                print(f"AI profile not found in config file")
            else:
                if config['ai'].get('api_key'):
                    self.api_key = config['ai']['api_key'] or OPENAI_API_KEY
                if config['ai'].get('url'):
                    self.api_url = f"{config['ai']['url']}" or OPENAI_API_URL
            return config['ai']
        except KeyError:
            print(f"AI profile not found in config file")
            return None
        
    @asynccontextmanager
    async def ch_connection(self):
        async with self.clickhouse.get_connection() as conn: 
            try:
                yield conn
            except Exception as e:
                print("Error:",e)
            finally:
                pass

    @asynccontextmanager
    async def get_llm_agent(self):
        if self.model_type == 'ollama':
            self.llm = ChatOllama(model=self.llm_model or "llama3.2", temperature=0.3, base_url=self.api_url )

        elif self.model_type =="deepseek":
            from langchain_deepseek import ChatDeepSeek
            self.llm = ChatDeepSeek(
                model= self.llm_model or "deepseek-chat",
                api_key=self.api_key,
            )
        elif self.model_type =="google":
            from langchain_google_genai import ChatGoogleGenerativeAI
            self.llm = ChatGoogleGenerativeAI(
                model= self.llm_model or "gemini-2.5-flash",
                api_key=self.api_key,
            )
        elif self.model_type == 'openai':
            from langchain_openai import ChatOpenAI
            self.llm = ChatOpenAI(
                model= self.llm_model or "gpt-5-mini",
                api_key=self.api_key,
                rate_limiter = rate_limiter,
                response_format={"type": "json_object"},
                model_kwargs={
                    "verbosity": "low",  # For concise JSON output
                    "reasoning_effort": "minimal"  # For deterministic tasks like JSON generation
                }
            )

        elif self.model_type == "openrouter":
            from langchain_openai import ChatOpenAI
            self.llm = ChatOpenAI(
                model= self.llm_model or "openai/gpt-oss-20b:free",
                api_key=self.api_key,
                base_url = self.api_url,
                rate_limiter = rate_limiter,
                response_format={"type": "json_object"},
                model_kwargs={
                    "verbosity": "low",
                    "reasoning_effort": "minimal"  
                }
            )
        #elif self.model_type == "claude" or self.model_type == "anthropic":
        else:
            from langchain_anthropic  import ChatAnthropic
            self.llm = ChatAnthropic(
                model= self.llm_model or "claude-3-7-sonnet-20250219",
                api_key=self.api_key,
                rate_limiter = rate_limiter,
                max_tokens =1024,
                model_kwargs={
                    "extra_headers": {"anthropic-beta": "token-efficient-tools-2025-02-19"}
                },
            )
        yield self.llm

    async def execute_query(self, sql):
        """Execute query and return results in JSON format"""
        async with self.ch_connection() as client:
            try:
                modified_sql = sql.replace('```sql', '').replace('```', '')
                result = await client.query(modified_sql)
                return {
                    'columns': list(result.column_names),
                    'data': result.result_rows,
                    'rows':  result.row_count
                }
            except Exception as e:
                return {'error': str(e)}
            
    async def process_query(self, prompt: str) -> str:   
        extracted_data = self.extract_template_variables(prompt)
        prompt_vars = {
                "fields": ",".join(extracted_data["fields"]),
                "periods": ", ".join(extracted_data["periods"]),
                "location_type": extracted_data["location_type"],
                "location": extracted_data["location"],
                "input": ""  # Additional input if needed
            }
        return await self.pre_process_query(prompt_vars)
    async def pre_process_query(self, prompt: Dict[str, Any]) -> str:
        try:
            async with self.get_llm_agent() as llm:
                chain = self.prompt_template | llm | StrOutputParser(pydantic_output=QueryStr)

                intent = await chain.ainvoke(prompt)

                # Generate SQL
                #sql = self.generate_sql(intent)
                self.logger.info(f"Generated SQL: {intent}")
                return intent

        except Exception as e:
            self.logger.error(f"Error processing query: {str(e)}")
            raise
    async def process_batch(self,prompts: list[str]):
        import asyncio
        return await asyncio.gather(
            *[self.process_query(p) for p in prompts]
        )
    def generate_sql(self, intent: QueryIntent) -> str:
        """Generate SQL from structured intent"""
        sql_strategy = intent.get('intent')
        if sql_strategy not in self.sql_strategies:
            raise NotImplementedError(f"Intent {sql_strategy} not supported")
        return self.sql_strategies[sql_strategy](intent)

    def _generate_top_records_sql(self, intent: QueryIntent) -> str:
        """Generate SQL for top records query"""
        intent_columns = intent.get('columns',[])
        columns = ", ".join(intent_columns)
        order_by = intent.get('order_by') or intent_columns[-1]
        return f"""
            SELECT {columns}
            FROM {intent.get('table')}
            ORDER BY {order_by} {intent.get('order_direction','DESC')}
            LIMIT {intent.get('limit',10)}
        """.strip()

    def _generate_filter_sql(self, intent: QueryIntent) -> str:
        columns = ", ".join(intent.get('columns',[]))
        where_clauses = [f"{k} = '{v}'" for k, v in intent.get('filters',{}).items()]
        where = " AND ".join(where_clauses) if where_clauses else "1=1"
        return f"""
            SELECT {columns}
            FROM {intent.get('table')}
            WHERE {where}
            LIMIT {intent.get('limit',10)}
        """.strip()

    def _generate_aggregate_sql(self, intent: QueryIntent) -> str:
        raise NotImplementedError("Aggregate queries not yet implemented")


    def extract_template_variables(self,input_str: str) -> Dict[str, Union[str, List[str]]]:
        """
        Extracts variables from sentences following patterns like:
        - "[fields: malaria, cholera]"
        - "[periods: 2023, quarters in 2024]"
        - "[location: Karamoja]"
        
        Returns a dictionary with keys: fields, periods, location_type, location
        """
        result = {
            "fields": [],
            "periods": [],
            "location_type": None,
            "location": None
        }
        
        # Extract fields
        fields_match = re.search(r'\[fields:\s*(.+?)\]', input_str)
        if fields_match:
            fields_str = fields_match.group(1)
            result["fields"] = [f.strip() for f in fields_str.split(',')]
        
        # Extract periods
        periods_match = re.search(r'\[periods:\s*(.+?)\]', input_str)
        if periods_match:
            periods_str = periods_match.group(1)
            result["periods"] = [p.strip() for p in periods_str.split(',')]
        
        # Extract location and location_type
        location_match = re.search(r'\[location:\s*(.+?)\]', input_str)
        if location_match:
            location_str = location_match.group(1).strip()
            result["location"] = location_str
            
            # Simple heuristic to determine location type
            if any(level2 in location_str.lower() for  level2 in ['region', 'province', 'level 2']):
                result["location_type"] = "region, province"
            elif any(word in location_str.lower() for word in ['district', 'county']):
                result["location_type"] = "district, county"
            elif any(word in location_str.lower() for word in ['sector', 'subcounty', 'ward']):
                result["location_type"] = "sector, subcounty, ward"
            else:
                result["location_type"] = "area"  # default
        
        return result


    async def llm_json_agent(self, query_results: Any):
        from fastapi.responses import JSONResponse
        async with self.get_llm_agent() as model:
            context = """
            You are an expert data visualization specialist using Apache ECharts. 
            Generate a complete ECharts configuration in JSON format based on the query result data from clickhouse database. 
            If the user asks for a chart, return an echarts json response.
            Choose the most appropriate chart type from: Line, Bar, Stacked Bar, Pie, Polar, Gauge, or Scatter based on the data characteristics.
            """
            user_prompt = """
            Objective:
            Generate a valid  and well formatted Apache ECharts JSON configuration based on the results of a ClickHouse query. 
            The AI Apache ECharts Analytics and Visualization Developer should interpret the query response and automatically determine the best chart type, structure the data, and apply appropriate styling.
            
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
                4. Ensure the title of the chart fits - Allow word breaks and a minimum font size of 8px
                5. If the title of the chart does not fit or long, re-summarize the title to keep short.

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

            CRITICAL REQUIREMENTS:
                1. Minimum Font Size: All text elements (axis labels, legend, title, data labels) must have a minimum font size of 8px
                2. Title Optimization: The chart title must use word breaks and appropriate styling to ensure it fits properly
                3. Auto-Detection Rules: Apply the following chart type detection logic:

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
                    - Bar charts: `barWidth: 0.8`, `itemStyle: {{ borderRadius: 3 }}`
                    - Line charts: Enable markers if dataset has <20 data points
                    - Pie charts: Use `innerSize: "40%"` for donut style when >5 categories
                    - Heatmaps: `showLegend: false` (if applicable)
                    - Title: Implement word breaking with `textStyle: {{ overflow: 'break', width: '90%' }}`

                D. Font Size Enforcement
                    - All text elements MUST have minimum 8px font size:
                    - axisLabel: {{ fontSize: 10 }} (minimum 8, adjust based on data density)
                    - legend: {{ textStyle: {{ fontSize: 10 }} }}
                    - title: {{ textStyle: {{ fontSize: 12 }} }} (adjust based on title length)
                    - label: {{ fontSize: 8 }} for data labels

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
                    - Suggest aggregation for large datasets and display the first 20 data points.
                5. Always include a legend

            Output Format:
                The output will be a valid JSON object representing the Apache ECharts Options configuration.
                The AI should generate a response in this format:

                A. Successful Chart Generation:
                    {{
                        "status": "success",
                        "chart_type": "bar",  // auto-detected
                        "config": {{
                            // Full Apache Charts JSON with title formatted like "title": {{
                                "text": "Chart Title",
                                "textStyle": {{
                                    "fontSize": 10,
                                    "overflow": "break",
                                    "width": "90%"
                                }},
                                "left": "center",
                                "top": 10
                            }},
                        }},
                        "explanations": [
                            "Detected time-based X-axis, using months as categories.",
                            "Two numerical series (revenue, expenses), using grouped bars.",
                            "Applied a corporate color scheme."
                        ],
                        "description":"summary of the analysis of chart"
                    }}
                B. Clarification Needed:
                    {{
                        "status": "clarification_needed",
                        "config": {{
                            // Full Apache Charts JSON - Probably to generate an empty chart.
                        }},
                        "questions": [
                            "Should the Y-axis start at zero or auto-scale?",
                            "Would you prefer a stacked or grouped bar chart?"
                        ]
                    }}

            Response Rules:
                - Analyze the data structure and apply the appropriate chart type detection
                - Ensure all font sizes meet minimum 8px requirement
                - Optimize title display with word breaking
                - Include appropriate tooltips and legends
                - Set reasonable margins and padding for good visual presentation
                - Ensure text labels are not overlapping 
                - Return ONLY the JSON configuration, no additional text
            Generate the Apache ECharts configuration for this data: ```{query_results}```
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

            chain = context_prompt | model | JsonOutputParser()
            query_results_dict = tuples_to_dicts(data=query_results.get('data',[]), columns=query_results.get('columns',[]))
            response = chain.invoke({ "query_results": query_results, "data": query_results_dict, "columns": query_results.get('columns',[]) })
            
            try:
                import json
                if isinstance(response, dict):
                    json_content = response
                elif isinstance(response, str):
                    json_content = json.loads(response)
                else:
                    text = response.text()
                    print("X",text)
                    print("Type:",type(text))
                    if text:
                        json_content = text
                    else:
                        json_content = {"response": str(response)}
            except json.JSONDecodeError as e:
                json_content = {"error": "Failed to parse JSON response", "raw_response": str(response)}
            
            return JSONResponse(content=json_content)
