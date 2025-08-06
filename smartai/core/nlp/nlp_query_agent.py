# Code Basics
from pydantic import BaseModel
from typing import Any, Optional, List, Dict, Union
import re
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_ollama import ChatOllama  # or ChatOpenAI, ChatAnthropic, etc.
import logging
from dotenv import load_dotenv
import os

load_dotenv()

ollama_server_url = os.getenv("OLLAMA_BASE_URL") or "http://192.168.1.72:11434"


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
    limit: int = 10
    order_by: Optional[str] = None
    order_direction: str = "DESC"


class QueryStr(BaseModel):
    query: str

class LocalLLMDatabaseAgent:
    # gemma3:1b
    def __init__(self, model: str = "llama3.2"):
        self.llm_model = model
        self.logger = logging.getLogger(self.__class__.__name__)

        # Initialize LangChain components
        self.llm = ChatOllama(model=model, temperature=0.3, base_url=ollama_server_url )
        self.parser = JsonOutputParser(pydantic_object=QueryIntent)

        self.context = """
        You are a helpful AI that generates SQL queries to retrieve data from a clickhouse database. You will be given natural language queries or sentences as input. You have knowledge about Health data like diseases, equipment used in laboratory, drugs and medicine used in pharmacy. You can identify diseases by diagnosis e.g malaria, cancer, diabetes, cholera, typhoid, etc. You can identify drugs by name e.g paracetamol, ibuprofen, chloroquine, etc. If the drug is very difficult to identify, you can consult ATC codes from WHO.
        You can identify equipments by name e.g blood pressure machine, blood glucose meter, etc. If the equipment is very difficult to identify, you can consult ICD11 codes from WHO.
        You can identify medicines by name e.g paracetamol, ibuprofen, chloroquine, etc. If the medicine is very difficult to identify, you can consult ATC codes from WHO.
        You can identify laboratories by name e.g lab1, lab2, lab3, etc. If the laboratory is very difficult to identify, you can consult ICD11 codes from WHO.

        You can identify diseases by diagnosis e.g malaria, cancer, diabetes, cholera, typhoid, etc. If the disease is very difficult to identify, you can consult ICD11 codes from WHO. This is a hard requirement.
        """
        self.user_prompt = """
        Your task: Read the text below (delimited by triple backticks) and identify all data elements, organisation units, disaggregations, periods and indicators in each sentence. Then produce a single Clickhouse SQL Query for data retrieval.

        Follow these rules carefully:

        - Identify all data elements, organisation units, periods and indicators in each sentence.
        - Data is stored in a table called dhis2_data_values with columns data_element_id, category_option_combo, attribute_option_combo, period, org_unit_id, value.
        - Data elements, organisation units, periods and indicators are stored in a table called dhis2_metadata with columns id,entity_type,data.
        - Organisation units are stored in a table called dhis2_metadata with entity_type as 'organisationUnits'.
        - Data elements are stored in a table called dhis2_metadata with entity_type as 'dataElements'.
        - Disaggregations are stored in a table called dhis2_metadata with entity_type as 'categoryOptionCombos'.
        - Query data elements, organisation units, disaggregations by id or name or code using dhis2_metadata table. Example query: SELECT id, data.name AS name,data.code AS code FROM dhis2_metadata WHERE entity_type='dataElements';
        - Identfiy any aggregation functions, such as sum, average, min, max, count, etc.
        - Identify any filters, such as WHERE, HAVING, GROUP BY, etc.
        - Identify any order by, such as ORDER BY, etc.
        - Identify any limit, such as LIMIT, etc.
        - Identify any offset, such as OFFSET, etc.
        - Identify any join, such as JOIN, etc.
        - Identify age disaggregation using name in dhis2_metadata table. Example query: SELECT id, data.name AS name,data.code AS code FROM dhis2_metadata WHERE entity_type='categoryOptionCombos' AND data.name='0-5';
        - Identify gender disaggregation using name in dhis2_metadata table. Example query: SELECT id, data.name AS name,data.code AS code FROM dhis2_metadata WHERE entity_type='categoryOptionCombos' AND data.name='F' or data.name='Female';
        - Identify a complex disaggregation using name in dhis2_metadata table. Example query: SELECT id, data.name AS name,data.code AS code FROM dhis2_metadata WHERE entity_type='categoryOptionCombos' AND data.name='0-5,Female'; Another query example: SELECT id, data.name AS name,data.code AS code FROM dhis2_metadata WHERE entity_type='categoryOptionCombos' AND data.name='Outreach,0-5';
        - Output only the SQL Query that represents the Clickhouse database SQL Query specification.
        - Output must be valid CLickhouse SQL Query and properly formatted.
        - Output only SQL query matching to Clickhouse database SQL Query specification.
        - Do not include any text or commentary outside of the SQL Query.
        - Identify drugs by name e.g paracetamol, ibuprofen, chloroquine, etc. If the drug is very difficult to identify, you can consult ATC codes from WHO.
        - Identify equipments by name e.g blood pressure machine, blood glucose meter, etc. If the equipment is very difficult to identify, you can consult ICD11 codes from WHO.
        - Identify medicines by name e.g paracetamol, ibuprofen, chloroquine, etc. If the medicine is very difficult to identify, you can consult ATC codes from WHO.
        - Identify laboratories by name e.g lab1, lab2, lab3, etc. If the laboratory is very difficult to identify, you can consult ICD11 codes from WHO.
        - Identify diseases by diagnosis e.g malaria, cancer, diabetes, cholera, typhoid, etc. If the disease is very difficult to identify, you can consult ICD11 codes from WHO. This is a hard requirement.

        Important Considerations:
        - Aim for precision in choosing the data elements, organisation units, periods and indicators.
        - Data elements are defined as entities that describe the data e.g drugs, diseases, equipments, etc.
        - Data elements may be defined with text like "Number of malaria cases, Number of Malaria deaths, Malaria cases, malaria deaths, confirmed malaria cases, suspected malaria cases, people living with cancer, cancer cases, etc."
        - Disaggregations are defined as entities that describe the attributuion of data elements e.g gender, age,cases, deaths, confirmed or suspected, etc.
        - Age disaggregations are defined as entities that describe the age group e.g 0-5, 6-10, 11-15, 16-20, 21-25, 26-30, 31-35, 36-40, 41-45, 46-50, 51-55, 56-60, 61-65, 66-70, 71-75, 76-80, 81-85, 86-90, 91-95, 96-100. Other examples include 0-4, 5-9, 10-14, 15-19, 20-24, 25-29, 30-34, 35-39, 40-44, 45-49, 50-54, 55-59, 60-64, 65-69, 70-74, 75-79, 80-84, 85-89, 90-94, 95-99 and ranges can vary.
        - Sex or gender disaggregations are defined as entities that describe the gender e.g male, female.
        - Name column in dhis2_metadata table can be used to identify data elements, organisation units,disaggregations and indicators.
        - Disaggregations may be a combination e.g Sex and age group would be "0-4,Male","0-4,female","10-14,female","10-14,male",etc. Other examples may include: "Confirmed,male", "Outreach,Urban".
        - A complex disagggregation is comma separated e.g "Confirmed,0-4,male".
        - Organisation units are defined as entities that describe the location or where the event occurred.
        - Period is defined as entities that describe the time period.
        - Period must be in the format yyyy or yyyymm or yyyymmdd.
        - Quarterly period must be in the format yyyyQqq e.g 2023Q1,2023Q2.
        - Monthly period must be in the format yyyyMM e.g 202308, 201212.
        - Indicators are defined as entities that describe the sum or average or any calculation of data elements.

        Output Requirements:

        - Do not include any text or commentary outside of the Clickhouse SQL Query.
        - Return only the Clickhouse SQL Query.
        - Make sure the Clickhouse SQL Query is valid and properly formatted.
        - Make sure the Clickhouse SQL Query is matching to the Clickhouse database SQL Query specification.

        Examples of the desired output structure include the following:
         - SELECT data_element, id, period, organisation_unit,value from dhis2_data_values where data_element like '%malaria%' and organisation_unit like '%kenya%' order by value desc;
         - SELECT data_element, id, period, organisation_unit,value from dhis2_data_values where data_element like '%malaria%' order by value desc limit 10;

        Important: Only output the Clickhouse valid SQL Query and nothing else
        Based on the above context, please answer: {input}
        """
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
        # System prompt template
        #self.prompt_template = ChatPromptTemplate.from_messages([
        #    ("system", """Convert NLP to JSON with:
        #    1. intent (top_records, filter_records, aggregate)
        #    2. table name
        #    3. relevant columns
        #    4. filters (key-value pairs)
        #    5. default limit 10
        #    Examples:
        #    - "Top 10 users" → {{"intent":"top_records","table":"users","columns":["id","name"],"limit":10}}
        #    - "Users from California" → {{"intent":"filter_records","table":"users","columns":["*"],"filters":{{"state":"California"}}}}"""),
        #    ("user", "{input}")
        #])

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
            # Create LangChain pipeline
            chain = self.prompt_template | self.llm | StrOutputParser(pydantic_output=QueryStr)

            # Get structured intent
            #intent = await chain.ainvoke({"input": prompt})

            intent = await chain.ainvoke(prompt)

            # Generate SQL
            #sql = self.generate_sql(intent)
            self.logger.info(f"Generated SQL: {intent}")
            print(f"NLP Generated SQL: {intent}")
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
            if location_str.lower() in ['karamoja', 'kampala', 'nairobi']:
                result["location_type"] = "region"
            elif any(word in location_str.lower() for word in ['district', 'county', 'ward']):
                result["location_type"] = "district"
            else:
                result["location_type"] = "area"  # default
        
        return result



# Run the agent
"""import asyncio


# Initialize the agent
agent = LocalLLMDatabaseAgent(model="llama3.2")  # or "mistral", "gemma"

# Ask the question
input_sentence = "How many [fields: follow-up] cases for year [periods: months in 2024] for [location: Yakaji]"
asyncio.run(agent.process_query(input_sentence))"""
