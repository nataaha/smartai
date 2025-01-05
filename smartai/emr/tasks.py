

import docarray
from pydantic import BaseModel

"""
[
    {
        id: 1,
        taskOrder: 10,
        taskEnrollment: "Joe Done of NID78909191909 has registered at Virka Hospital at 11.00pm.",
    }
    {
        id: 2,
        refTaskOrder: 10,
        taskPayment: "Patient 1 has paid USD 10 for General testing, TB, HIV",  
    }
    
]

taskDispense: "Pharmacy 1001 has dispensed 10 tabs of Panadol for 3 times a day",


"""
class PatientModel(BaseModel):
    id: str
    task: docarray
    
    