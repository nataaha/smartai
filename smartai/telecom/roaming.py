import json
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set
from dataclasses import dataclass
import random
import socket
import threading
import time

## SS7 Protocol Simulation ##

class SS7Message:
    def __init__(self, src: str, dst: str, msg_type: str, content: dict):
        self.src = src  # Source point code
        self.dst = dst  # Destination point code
        self.msg_type = msg_type  # MAP, CAP, INAP, etc.
        self.content = content
        self.timestamp = datetime.now()
    
    def to_dict(self):
        return {
            'src': self.src,
            'dst': self.dst,
            'type': self.msg_type,
            'content': self.content,
            'timestamp': self.timestamp.isoformat()
        }

class SS7Network:
    def __init__(self):
        self.nodes: Dict[str, 'SS7Node'] = {}
        self.routes: Dict[str, List[str]] = {}  # Routing table
        self.message_log: List[SS7Message] = []
    
    def add_node(self, node: 'SS7Node'):
        self.nodes[node.point_code] = node
        node.network = self
    
    def route_message(self, message: SS7Message):
        """Simulate SS7 message routing"""
        self.message_log.append(message)
        
        # Simple routing - in reality this would use STP routing tables
        if message.dst in self.nodes:
            time.sleep(0.1)  # Simulate network delay
            self.nodes[message.dst].receive_message(message)
        else:
            print(f"Warning: No route to {message.dst}")

class SS7Node:
    def __init__(self, point_code: str):
        self.point_code = point_code
        self.network: Optional[SS7Network] = None
    
    def send_message(self, dst: str, msg_type: str, content: dict):
        if self.network:
            message = SS7Message(self.point_code, dst, msg_type, content)
            self.network.route_message(message)
    
    def receive_message(self, message: SS7Message):
        """To be implemented by subclasses"""
        pass

## Roaming Agreements ##

@dataclass
class RoamingAgreement:
    home_network: str
    visited_network: str
    services: Set[str]  # voice, sms, data
    tariff: float  # Cost per minute/unit
    active: bool = True
    agreement_date: datetime = datetime.now()

## Enhanced Network Components ##

class EnhancedHLR(SS7Node):
    def __init__(self, network_id: str, point_code: str):
        super().__init__(point_code)
        self.network_id = network_id
        self.subscribers: Dict[str, Subscriber] = {}
        self.msisdn_to_imsi: Dict[str, str] = {}
        self.vlr_mappings: Dict[str, str] = {}  # VLR ID -> Network ID
        self.roaming_agreements: Dict[str, RoamingAgreement] = {}  # visited_network -> agreement
    
    def add_roaming_agreement(self, visited_network: str, services: Set[str], tariff: float):
        agreement = RoamingAgreement(
            home_network=self.network_id,
            visited_network=visited_network,
            services=services,
            tariff=tariff
        )
        self.roaming_agreements[visited_network] = agreement
    
    def check_roaming_agreement(self, visited_network: str, service: str) -> bool:
        agreement = self.roaming_agreements.get(visited_network)
        return agreement and agreement.active and (service in agreement.services)
    
    def receive_message(self, message: SS7Message):
        if message.msg_type == "MAP_UPDATE_LOCATION":
            imsi = message.content['imsi']
            vlr_id = message.content['vlr_id']
            location = message.content['location']
            
            subscriber = self.subscribers.get(imsi)
            if subscriber:
                # Check roaming agreement if this is a foreign VLR
                if vlr_id not in self.vlr_mappings or self.vlr_mappings[vlr_id] != self.network_id:
                    visited_network = self.vlr_mappings.get(vlr_id, "UNKNOWN")
                    if not self.check_roaming_agreement(visited_network, 'voice'):
                        self.send_message(message.src, "MAP_UPDATE_LOCATION_ACK", {
                            'imsi': imsi,
                            'success': False,
                            'reason': "No roaming agreement"
                        })
                        return
                
                subscriber.update_location(vlr_id, location)
                self.send_message(message.src, "MAP_UPDATE_LOCATION_ACK", {
                    'imsi': imsi,
                    'success': True,
                    'auth_data': subscriber.authentication_data
                })
        
        elif message.msg_type == "MAP_PROVIDE_ROAMING_NUMBER":
            msisdn = message.content['msisdn']
            imsi = self.msisdn_to_imsi.get(msisdn)
            if imsi and imsi in self.subscribers:
                subscriber = self.subscribers[imsi]
                if subscriber.current_vlr:
                    self.send_message(subscriber.current_vlr, "MAP_PROVIDE_ROAMING_NUMBER_FWD", {
                        'msisdn': msisdn,
                        'target_vlr': subscriber.current_vlr
                    })
                else:
                    self.send_message(message.src, "MAP_PROVIDE_ROAMING_NUMBER_ACK", {
                        'msisdn': msisdn,
                        'success': False,
                        'reason': "Subscriber not available"
                    })

class EnhancedVLR(SS7Node):
    def __init__(self, vlr_id: str, hlr: EnhancedHLR, point_code: str):
        super().__init__(point_code)
        self.vlr_id = vlr_id
        self.hlr = hlr
        self.visitors: Dict[str, Subscriber] = {}
        self.location_areas: List[str] = []
        self.temporary_identities: Dict[str, str] = {}  # TMSI -> IMSI
    
    def subscriber_enters_area(self, imsi: str, location_area: str):
        if location_area not in self.location_areas:
            return False
        
        # Generate temporary identity (TMSI)
        tmsi = f"TMSI_{random.randint(10000000, 99999999)}"
        self.temporary_identities[tmsi] = imsi
        
        # Send location update to HLR via SS7
        self.send_message(self.hlr.point_code, "MAP_UPDATE_LOCATION", {
            'imsi': imsi,
            'vlr_id': self.vlr_id,
            'location': location_area,
            'tmsi': tmsi
        })
        
        return True
    
    def receive_message(self, message: SS7Message):
        if message.msg_type == "MAP_UPDATE_LOCATION_ACK":
            if message.content['success']:
                imsi = message.content['imsi']
                subscriber = self.hlr.get_subscriber_by_imsi(imsi)
                if subscriber:
                    self.visitors[imsi] = subscriber
                    print(f"Subscriber {imsi} successfully registered in VLR")
        
        elif message.msg_type == "MAP_PROVIDE_ROAMING_NUMBER_FWD":
            msisdn = message.content['msisdn']
            subscriber = next((s for s in self.visitors.values() if s.msisdn == msisdn), None)
            if subscriber:
                # Generate Mobile Station Roaming Number (MSRN)
                msrn = f"{random.randint(100, 999)}{subscriber.msisdn[-7:]}"
                self.send_message(message.src, "MAP_PROVIDE_ROAMING_NUMBER_ACK", {
                    'msisdn': msisdn,
                    'msrn': msrn,
                    'success': True
                })

## Network Simulation ##

class MobileNetworkSimulator:
    def __init__(self):
        self.ss7_network = SS7Network()
        self.hlrs: Dict[str, EnhancedHLR] = {}
        self.vlrs: Dict[str, EnhancedVLR] = {}
    
    def add_hlr(self, network_id: str, point_code: str) -> EnhancedHLR:
        hlr = EnhancedHLR(network_id, point_code)
        self.hlrs[network_id] = hlr
        self.ss7_network.add_node(hlr)
        return hlr
    
    def add_vlr(self, vlr_id: str, hlr: EnhancedHLR, point_code: str) -> EnhancedVLR:
        vlr = EnhancedVLR(vlr_id, hlr, point_code)
        self.vlrs[vlr_id] = vlr
        self.ss7_network.add_node(vlr)
        hlr.vlr_mappings[vlr_id] = hlr.network_id
        return vlr
    
    def establish_roaming(self, home_network: str, visited_network: str, services: Set[str], tariff: float):
        if home_network in self.hlrs:
            self.hlrs[home_network].add_roaming_agreement(visited_network, services, tariff)
    
    def simulate_subscriber_movement(self, imsi: str, from_vlr: Optional[str], to_vlr: str):
        if from_vlr and from_vlr in self.vlrs:
            self.vlrs[from_vlr].subscriber_leaves_area(imsi)
        
        if to_vlr in self.vlrs:
            self.vlrs[to_vlr].subscriber_enters_area(imsi, "LA_" + to_vlr.split('_')[-1])

## Usage Example ##

def main():
    # Create simulation environment
    simulator = MobileNetworkSimulator()
    
    # Create two mobile networks with HLRs
    hlr1 = simulator.add_hlr("MNO_001", "1.1.1")
    hlr2 = simulator.add_hlr("MNO_002", "1.1.2")
    
    # Create VLRs for each network
    vlr1_1 = simulator.add_vlr("VLR_001_1", hlr1, "1.2.1")
    vlr1_2 = simulator.add_vlr("VLR_001_2", hlr1, "1.2.2")
    vlr2_1 = simulator.add_vlr("VLR_002_1", hlr2, "1.3.1")
    
    # Add location areas to VLRs
    vlr1_1.add_location_area("LA_001")
    vlr1_2.add_location_area("LA_002")
    vlr2_1.add_location_area("LA_101")
    
    # Create subscribers
    subscriber1 = Subscriber("IMSI001", "1234567890", "MNO_001")
    subscriber2 = Subscriber("IMSI002", "2345678901", "MNO_001")
    subscriber3 = Subscriber("IMSI003", "3456789012", "MNO_002")
    
    # Add subscribers to their respective HLRs
    hlr1.add_subscriber(subscriber1)
    hlr1.add_subscriber(subscriber2)
    hlr2.add_subscriber(subscriber3)
    
    # Establish roaming agreements
    simulator.establish_roaming("MNO_001", "MNO_002", {'voice', 'sms', 'data'}, 0.25)
    simulator.establish_roaming("MNO_002", "MNO_001", {'voice', 'sms'}, 0.30)
    
    # Simulate subscriber movement
    print("Subscriber 1 moves to VLR 1.1")
    simulator.simulate_subscriber_movement("IMSI001", None, "VLR_001_1")
    
    print("\nSubscriber 1 moves to foreign network VLR")
    simulator.simulate_subscriber_movement("IMSI001", "VLR_001_1", "VLR_002_1")
    
    # Wait for SS7 messages to process
    time.sleep(1)
    
    # Print status
    print("\nHLR 1 Status:")
    print(json.dumps(hlr1.to_dict(), indent=2))
    
    print("\nVLR 2.1 Status:")
    print(json.dumps(vlr2_1.to_dict(), indent=2))
    
    # Simulate incoming call to roaming subscriber
    print("\nIncoming call to roaming subscriber...")
    vlr1_1.send_message(hlr1.point_code, "MAP_PROVIDE_ROAMING_NUMBER", {
        'msisdn': "1234567890",
        'calling_party': "9876543210"
    })
    
    time.sleep(0.5)

if __name__ == "__main__":
    main()