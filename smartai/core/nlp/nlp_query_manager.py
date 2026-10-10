import json
import os
from contextlib import asynccontextmanager
from typing import Optional
from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.core.settings import get_base_settings
from smartai.utils.optional import require
from openai import OpenAI
import ollama  
from dotenv import load_dotenv
from datetime import datetime



load_dotenv()

ollama_server_url = os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434"
class DateTimeEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        return super().default(obj)
    
class NLPQueryManager:
    """
    # Initialize with preferred model type
    processor = NLPQueryManager(model_type='ollama')  # or 'openai', 'local'
    
    # Example prompt and table
    user_prompt = "Show me the top 5 products by sales volume last month"
    table_name = "sales_data"
    
    # Process the prompt
    result = processor.process_prompt(user_prompt, table_name)
    print(json.dumps(result, indent=2))
    """
    def __init__(self, model_type: str='ollama', db_name: Optional[str] = None):
        """
        Initialize with preferred NLP model type
        Options: 'openai', 'local', 'ollama'
        """
        if db_name is None:
            settings = get_base_settings()
            db_name = settings.connections.database or settings.clickhouse.database
        self.clickhouse = ClickhouseManager(database=db_name)
        self.model_type = model_type
        # Initialize NLP components based on selected model type
        if model_type == 'local':
            # A local model needs the `nlp-local` extra (transformers + torch).
            pipeline = require('transformers', 'nlp-local').pipeline
            self.nlp_pipeline = pipeline("text2sql", model="defog/sqlcoder-7b-2",do_sample=False, num_beams=5)
        elif model_type == 'openai':
            self.openai_client = OpenAI(api_key='your_api_key')
        elif model_type == 'ollama':
            self.ollama_client = ollama.Client(
                host=ollama_server_url,
            )
        
    @asynccontextmanager
    async def ch_connection(self):
        async with self.clickhouse.get_connection() as conn: 
            try:
                yield conn
            except Exception as e:
                print("Error:",e)
            finally:
                pass

    async def get_schema_info(self, table_name: Optional[str] = 'dhis2_data_enriched'):
        """Retrieve schema information for a specific table"""
        async with self.ch_connection() as client:
            schema = await client.query(f"DESCRIBE TABLE {table_name}")
            return {
                'columns': schema.result_columns[0],
                'types': schema.result_columns[1]
            }

    async def generate_sql(self, prompt:Optional[str]="", table_name:Optional[str]="dhis2_data_enriched"):
        """Generate SQL from natural language prompt"""
        schema = await self.get_schema_info(table_name)
        schema_context = f"""
        ClickHouse Table Schema for {table_name}:
        Columns: {', '.join(schema['columns'])}
        Column Types: {', '.join(schema['types'])}
        """
        
        if self.model_type == 'openai':
            response = self.openai_client.chat.completions.create(
                model="gpt-4",
                messages=[
                    {"role": "system", "content": f"You are a ClickHouse SQL expert. {schema_context}"},
                    {"role": "user", "content": f"Convert this to ClickHouse SQL: {prompt}"}
                ],
                temperature=0.3
            )
            return response.choices[0].message.content.strip()
        
        elif self.model_type == 'local':
            result = self.nlp_pipeline(f"{schema_context}\n{prompt}")
            return result[0]['generated_text']
        
        elif self.model_type == 'ollama':
            """
                model = OllamaLLM(
                model="qwen2.5-coder:3b",
                temperature=0.7,
                base_url=ollama_server_url,
                stream=True
            )
            """
            response = self.ollama_client.generate(
                model="qwen2.5-coder:3b",
                prompt=f"{schema_context}\nConvert this to ClickHouse SQL: {prompt}. Date format is ISO.Remove markdown code blocks from response.Ensure only valid Clickhouse SQL is returned as response.",
                options={
                    'temperature': 0.3,
                    'stop': [';']
                }
            )
            return response['response'] + ";"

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

    def summarize_results(self, results, original_prompt):
        """Summarize query results using Ollama"""
        if self.model_type == 'ollama':
            data_str = json.dumps(results['data'],cls=DateTimeEncoder)
            prompt = f"""
            Based on the original question '{original_prompt}',
            summarize these results for a business dashboard:
            {data_str}
            """
            response = self.ollama_client.generate(
                model="llama3.2",
                prompt=prompt,
                options={'temperature': 0.3}
            )
            return response['response']
        return results['summary']

    async def process_prompt(self, prompt: Optional[str]="", table_name:Optional[str]="dhis2_data_enriched"):
        """End-to-end processing of NLP prompt"""
        # Step 1: Generate SQL
        sql = await self.generate_sql(prompt, table_name)
        print(f"Generated SQL: {sql}")
        
        # Step 2: Execute Query
        results = await self.execute_query(sql)
        if 'error' in results:
            return {'error': results['error']}
        print(f"Query Results: {results}")
        # Step 3: Summarize Results
        summary = self.summarize_results(results, prompt)
        
        # Step 4: Format for Visualization
        return self.format_for_visualization(results, summary, prompt)

    def format_for_visualization(self, results, summary, prompt):
        """Format results for eCharts or similar visualization"""
        if 'columns' not in results or not results['data']:
            return {'error': 'No data returned'}
            
        # Basic histogram format (adapt based on your needs)
        return {
            'title': {
                'text': prompt,
                'subtext': summary
            },
            'tooltip': {},
            'xAxis': {
                'type': 'category',
                'data': results['columns']
            },
            'yAxis': {'type': 'value'},
            'series': [{
                'name': 'Values',
                'type': 'bar',
                'data': results['data'][0] if results['data'] else []
            }],
            'raw_data': results['data']
        }
    def remove_markdown_code_blocks(sql_query):
        """Remove markdown code block syntax from a SQL query."""
        # Remove starting ```sql or ```
        if sql_query.startswith('```sql'):
            sql_query = sql_query[6:]
        elif sql_query.startswith('```'):
            sql_query = sql_query[3:]
        
        # Remove ending ```
        if sql_query.endswith('```'):
            sql_query = sql_query[:-3]
        
        return sql_query.strip()