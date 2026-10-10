import logging
from typing import Dict
from fastapi import HTTPException
from datetime import datetime, timedelta
import uuid
from typing import Dict

from smartai.server.gateways.schemas import RegistrationData, UssdModel
# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# In-memory session store (use Redis in production)
sessions: Dict[str, dict] = {}

def ussd_manager(request: UssdModel):
  session_id   = request.sessionId
  serviceCode  = request.serviceCode
  phone_number = request.phoneNumber
  text         = request.text

  if text      == '' or text is None:
      response  = "CON What would you want to check \n"
      response += "1. My Account \n"
      response += "2. My phone number"

  elif text    == '1':
      response  = "CON Choose account information you want to view \n"
      response += "1. Account number"

  elif text   == '2':
      response = "END Your phone number is " + phone_number

  elif text  == '1*1':
      accountNumber  = "ACC1001"
      response       = "END Your account number is " + accountNumber

  else :
      response = "END Invalid choice"

  # Send the response back to the API
  return response

async def handle_ussd(request: UssdModel):
    session_id   = request.sessionId
    serviceCode  = request.serviceCode
    phone_number = request.phoneNumber
    text         = request.text

    try:
        user_input = text.strip()
        input_parts = user_input.split('*') if user_input else []
        
        session = sessions.get(session_id)
        
        # Handle session timeout
        if session and session.is_expired():
            del sessions[session_id]
            session = None
            
        if not session:
            session = USSDState(phone_number)
            sessions[session_id] = session
            response = "CON Welcome to Registration\n1. Register\n2. Exit"
            return response

        session.update_activity()
        
        # Determine current step based on previous state and new input
        if session.current_step == 0:  # Initial menu
            if user_input == "1":
                session.current_step = 1
                response = "CON Please enter your full name:"
            elif user_input == "2":
                del sessions[session_id]
                response = "END Thank you. Goodbye!"
            else:
                response = "CON Invalid choice\n1. Register\n2. Exit"
                
        elif session.current_step == 1:  # Name collection
            if user_input and not user_input.isdigit():  # Basic name validation
                session.name = user_input
                session.current_step = 2
                response = f"CON Confirm details:\nName: {session.name}\n1. Confirm\n2. Edit"
            else:
                response = "CON Invalid name. Please enter your full name:"
                
        elif session.current_step == 2:  # Confirmation
            if user_input == "1":  # Confirm
                # save_registration(session.phone_number, session.name)
                del sessions[session_id]
                response = f"END Registration complete! Thank you {session.name}."
            elif user_input == "2":  # Edit
                session.current_step = 1
                response = "CON Please enter your full name:"
            else:
                response = f"CON Invalid choice\n1. Confirm\n2. Edit\nName: {session.name}"
        
        return response
    
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


class USSDState:
    def __init__(self, phone_number: str):
        self.phone_number = phone_number
        self.current_step = 0  # 0=start, 1=name, 2=confirmation
        self.name = None
        self.last_active = datetime.now()
        self.session_id = str(uuid.uuid4())

    def is_expired(self):
        return (datetime.now() - self.last_active) > timedelta(seconds=45)

    def update_activity(self):
        self.last_active = datetime.now()


"""
TO Be implemented
# Valkey integration (the `cache:` server; see smartai.connection.cache_manager)
import valkey
r = valkey.Valkey(host='localhost', port=6379, db=0)

def get_session(session_id):
    data = r.get(f"ussd:{session_id}")
    return json.loads(data) if data else None

def save_session(session):
    r.setex(f"ussd:{session.session_id}", 
            timedelta(seconds=45),
            json.dumps(vars(session)))

def validate_name(name: str):
    return (2 <= len(name) <= 100 
            and all(c.isalpha() or c.isspace() for c in name))

async def save_registration(phone: str, name: str):
    async with Database() as db:
        await db.execute(
            "INSERT INTO users (phone, name) VALUES (?, ?)",
            (phone, name)
        )           

"""