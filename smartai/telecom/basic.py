import json
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional

"""
Example
def main():
    # Create a home network HLR
    hlr = HLR("MNO_001")
    
    # Create some subscribers
    subscriber1 = Subscriber("IMSI001", "1234567890", "MNO_001")
    subscriber2 = Subscriber("IMSI002", "2345678901", "MNO_001")
    
    # Add subscribers to HLR
    hlr.add_subscriber(subscriber1)
    hlr.add_subscriber(subscriber2)
    
    # Create a VLR for a visiting network
    vlr = VLR("VLR_001", hlr)
    vlr.add_location_area("LA_001")
    vlr.add_location_area("LA_002")
    
    # Simulate subscriber moving into VLR coverage area
    vlr.subscriber_enters_area("IMSI001", "LA_001")
    
    # Print current status
    print("HLR Status:")
    print(json.dumps(hlr.to_dict(), indent=2))
    
    print("\nVLR Status:")
    print(json.dumps(vlr.to_dict(), indent=2))
    
    # Try to locate a subscriber
    subscriber = vlr.get_subscriber("IMSI001")
    if subscriber:
        print(f"\nFound subscriber {subscriber.msisdn} at {subscriber.current_location}")

if __name__ == "__main__":
    main()
"""
class Subscriber:
    def __init__(self, imsi: str, msisdn: str, home_network: str):
        self.imsi = imsi  # International Mobile Subscriber Identity
        self.msisdn = msisdn  # Mobile Station ISDN Number (phone number)
        self.home_network = home_network
        self.current_vlr: Optional[str] = None
        self.current_location: Optional[str] = None
        self.last_update = datetime.now()
        self.services = {
            'call': True,
            'sms': True,
            'data': True
        }
        self.authentication_data = {
            'key': str(uuid.uuid4()),
            'algorithm': 'MILENAGE'
        }

    def update_location(self, vlr_id: str, location: str):
        self.current_vlr = vlr_id
        self.current_location = location
        self.last_update = datetime.now()

    def to_dict(self):
        return {
            'imsi': self.imsi,
            'msisdn': self.msisdn,
            'home_network': self.home_network,
            'current_vlr': self.current_vlr,
            'current_location': self.current_location,
            'last_update': self.last_update.isoformat(),
            'services': self.services,
            'auth_data': self.authentication_data
        }


class HLR:
    def __init__(self, network_id: str):
        self.network_id = network_id
        self.subscribers: Dict[str, Subscriber] = {}  # IMSI -> Subscriber
        self.msisdn_to_imsi: Dict[str, str] = {}  # MSISDN -> IMSI
        self.vlr_mappings: Dict[str, str] = {}  # VLR ID -> Network ID

    def add_subscriber(self, subscriber: Subscriber):
        self.subscribers[subscriber.imsi] = subscriber
        self.msisdn_to_imsi[subscriber.msisdn] = subscriber.imsi

    def get_subscriber_by_imsi(self, imsi: str) -> Optional[Subscriber]:
        return self.subscribers.get(imsi)

    def get_subscriber_by_msisdn(self, msisdn: str) -> Optional[Subscriber]:
        imsi = self.msisdn_to_imsi.get(msisdn)
        return self.subscribers.get(imsi) if imsi else None

    def update_subscriber_location(self, imsi: str, vlr_id: str, location: str):
        subscriber = self.get_subscriber_by_imsi(imsi)
        if subscriber:
            subscriber.update_location(vlr_id, location)
            return True
        return False

    def register_vlr(self, vlr_id: str, network_id: str):
        self.vlr_mappings[vlr_id] = network_id

    def get_subscriber_auth_data(self, imsi: str) -> Optional[dict]:
        subscriber = self.get_subscriber_by_imsi(imsi)
        return subscriber.authentication_data if subscriber else None

    def to_dict(self):
        return {
            'network_id': self.network_id,
            'subscribers': {imsi: sub.to_dict() for imsi, sub in self.subscribers.items()},
            'vlr_mappings': self.vlr_mappings
        }


class VLR:
    def __init__(self, vlr_id: str, hlr: HLR):
        self.vlr_id = vlr_id
        self.hlr = hlr
        self.visitors: Dict[str, Subscriber] = {}  # IMSI -> Subscriber
        self.location_areas: List[str] = []  # List of location areas served by this VLR

    def add_location_area(self, area_id: str):
        if area_id not in self.location_areas:
            self.location_areas.append(area_id)

    def subscriber_enters_area(self, imsi: str, location_area: str) -> bool:
        if location_area not in self.location_areas:
            return False

        subscriber = self.hlr.get_subscriber_by_imsi(imsi)
        if not subscriber:
            return False

        # Update HLR with new location
        self.hlr.update_subscriber_location(imsi, self.vlr_id, location_area)
        
        # Add to visitor list
        self.visitors[imsi] = subscriber
        return True

    def subscriber_leaves_area(self, imsi: str):
        if imsi in self.visitors:
            del self.visitors[imsi]
            # In a real system, we would inform the HLR about this

    def get_subscriber(self, imsi: str) -> Optional[Subscriber]:
        return self.visitors.get(imsi)

    def get_subscriber_by_msisdn(self, msisdn: str) -> Optional[Subscriber]:
        imsi = self.hlr.msisdn_to_imsi.get(msisdn)
        return self.visitors.get(imsi) if imsi else None

    def to_dict(self):
        return {
            'vlr_id': self.vlr_id,
            'hlr_network': self.hlr.network_id,
            'location_areas': self.location_areas,
            'visitors': {imsi: sub.to_dict() for imsi, sub in self.visitors.items()}
        }