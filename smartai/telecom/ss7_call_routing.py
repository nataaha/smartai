import json
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple
from dataclasses import dataclass
import random
import hashlib
import hmac
from enum import Enum
from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes
import threading
import time
import socket

## SS7 Protocol Stack Implementation ##

class SS7Layer(Enum):
    MTP1 = "Message Transfer Part 1"  # Physical layer
    MTP2 = "Message Transfer Part 2"  # Data link layer
    MTP3 = "Message Transfer Part 3"  # Network layer
    SCCP = "Signaling Connection Control Part"
    TCAP = "Transaction Capabilities Application Part"
    MAP = "Mobile Application Part"
    CAP = "CAMEL Application Part"
    INAP = "Intelligent Network Application Part"

class SS7MessageType(Enum):
    MSU = "Message Signal Unit"  # Payload message
    LSSU = "Link Status Signal Unit"  # Link control
    FISU = "Fill-In Signal Unit"  # Acknowledgment

class SS7PointCode:
    def __init__(self, network: int, cluster: int, member: int):
        self.network = network
        self.cluster = cluster
        self.member = member
    
    def __str__(self):
        return f"{self.network}.{self.cluster}.{self.member}"

class SS7Header:
    def __init__(self, src: SS7PointCode, dst: SS7PointCode, sls: int, priority: int = 0):
        self.src = src
        self.dst = dst
        self.sls = sls  # Signaling Link Selection
        self.priority = priority

class SS7Message:
    def __init__(self, header: SS7Header, message_type: SS7MessageType, layer: SS7Layer, payload: dict):
        self.header = header
        self.message_type = message_type
        self.layer = layer
        self.payload = payload
        self.timestamp = datetime.now()
    
    def to_dict(self):
        return {
            'header': {
                'src': str(self.header.src),
                'dst': str(self.header.dst),
                'sls': self.header.sls,
                'priority': self.header.priority
            },
            'type': self.message_type.name,
            'layer': self.layer.name,
            'payload': self.payload,
            'timestamp': self.timestamp.isoformat()
        }

class SS7Network:
    def __init__(self):
        self.nodes: Dict[str, 'SS7Node'] = {}
        self.links: Dict[Tuple[str, str], Dict] = {}
        self.stps: Set[str] = set()  # Signal Transfer Points
        self.message_log: List[SS7Message] = []
        self.route_table: Dict[str, Dict] = {}  # Routing table
    
    def add_node(self, node: 'SS7Node'):
        self.nodes[str(node.point_code)] = node
        node.network = self
    
    def add_link(self, node1: str, node2: str, link_type: str = "A", capacity: int = 64):
        self.links[(node1, node2)] = {
            'type': link_type,  # A, B, C, D, etc.
            'capacity': capacity,  # kbps
            'status': 'active'
        }
    
    def add_stp(self, point_code: str):
        self.stps.add(point_code)
    
    def build_route_table(self):
        """Build routing table using Dijkstra's algorithm (simplified)"""
        # Simplified routing - in reality this would use actual SS7 routing rules
        for src in self.nodes:
            self.route_table[src] = {}
            for dst in self.nodes:
                if src == dst:
                    self.route_table[src][dst] = {'next_hop': src, 'cost': 0}
                else:
                    # Find a path via STPs if available
                    via_stp = next((stp for stp in self.stps if (src, stp) in self.links and (stp, dst) in self.links), None)
                    if via_stp:
                        self.route_table[src][dst] = {'next_hop': via_stp, 'cost': 2}
                    elif (src, dst) in self.links:
                        self.route_table[src][dst] = {'next_hop': dst, 'cost': 1}
                    else:
                        self.route_table[src][dst] = {'next_hop': None, 'cost': float('inf')}
    
    def route_message(self, message: SS7Message):
        """Route SS7 message through the network"""
        self.message_log.append(message)
        
        src = str(message.header.src)
        dst = str(message.header.dst)
        
        if dst not in self.nodes:
            print(f"Routing error: Destination {dst} not found")
            return
        
        route = self.route_table.get(src, {}).get(dst, {})
        if not route or route['cost'] == float('inf'):
            print(f"Routing error: No route from {src} to {dst}")
            return
        
        # Simulate network delay based on hops
        delay = 0.05 * route['cost']  # 50ms per hop
        time.sleep(delay)
        
        if route['next_hop'] == dst:
            # Direct delivery
            self.nodes[dst].receive_message(message)
        else:
            # Forward via STP
            stp = route['next_hop']
            print(f"Routing via STP {stp}")
            self.nodes[stp].receive_message(message)

class SS7Node:
    def __init__(self, point_code: SS7PointCode):
        self.point_code = point_code
        self.network: Optional[SS7Network] = None
        self.layer_handlers: Dict[SS7Layer, callable] = {}
    
    def register_layer_handler(self, layer: SS7Layer, handler: callable):
        self.layer_handlers[layer] = handler
    
    def send_message(self, dst: SS7PointCode, layer: SS7Layer, payload: dict, priority: int = 0):
        if self.network:
            header = SS7Header(self.point_code, dst, random.randint(0, 15), priority)
            message = SS7Message(header, SS7MessageType.MSU, layer, payload)
            self.network.route_message(message)
    
    def receive_message(self, message: SS7Message):
        handler = self.layer_handlers.get(message.layer)
        if handler:
            handler(message)
        else:
            print(f"No handler for layer {message.layer}")

## Advanced Roaming Agreements ##

class BillingModel(Enum):
    FLAT_RATE = "flat_rate"
    PER_MINUTE = "per_minute"
    PER_BYTE = "per_byte"
    PERCENTAGE = "percentage"

@dataclass
class RoamingService:
    name: str  # voice, sms, data
    allowed: bool
    billing_model: BillingModel
    rate: float  # Rate per unit
    qos: Optional[dict] = None  # Quality of Service parameters

@dataclass
class RoamingAgreement:
    home_network: str
    visited_network: str
    services: Dict[str, RoamingService]
    start_date: datetime
    end_date: datetime
    settlement_period: str = "monthly"
    credit_limit: Optional[float] = None
    active: bool = True
    
    def is_service_allowed(self, service: str) -> bool:
        svc = self.services.get(service)
        return svc and svc.allowed if svc else False
    
    def calculate_charge(self, service: str, usage: float) -> float:
        svc = self.services.get(service)
        if not svc or not svc.allowed:
            return 0.0
        
        if svc.billing_model == BillingModel.FLAT_RATE:
            return svc.rate
        elif svc.billing_model == BillingModel.PER_MINUTE:
            return svc.rate * usage
        elif svc.billing_model == BillingModel.PER_BYTE:
            return svc.rate * usage
        elif svc.billing_model == BillingModel.PERCENTAGE:
            return svc.rate * usage / 100
        return 0.0

## Enhanced HLR with SS7 and Roaming ##

class EnhancedHLR(SS7Node):
    def __init__(self, network_id: str, point_code: SS7PointCode):
        super().__init__(point_code)
        self.network_id = network_id
        self.subscribers: Dict[str, Subscriber] = {}
        self.msisdn_to_imsi: Dict[str, str] = {}
        self.vlr_mappings: Dict[str, str] = {}
        self.roaming_agreements: Dict[str, RoamingAgreement] = {}  # visited_network -> agreement
        self.serving_vlrs: Dict[str, str] = {}  # IMSI -> current VLR
        
        # Register MAP handler
        self.register_layer_handler(SS7Layer.MAP, self.handle_map_message)
    
    def add_roaming_agreement(self, visited_network: str, services: Dict[str, RoamingService], 
                             start_date: datetime, end_date: datetime):
        agreement = RoamingAgreement(
            home_network=self.network_id,
            visited_network=visited_network,
            services=services,
            start_date=start_date,
            end_date=end_date
        )
        self.roaming_agreements[visited_network] = agreement
    
    def check_roaming_agreement(self, visited_network: str, service: str) -> Tuple[bool, Optional[RoamingService]]:
        agreement = self.roaming_agreements.get(visited_network)
        if not agreement or not agreement.active:
            return (False, None)
        
        svc = agreement.services.get(service)
        return (svc.allowed if svc else False, svc)
    
    def handle_map_message(self, message: SS7Message):
        payload = message.payload
        msg_type = payload.get('type')
        
        if msg_type == "UPDATE_LOCATION":
            self.process_update_location(
                payload['imsi'],
                payload['vlr_id'],
                payload['location'],
                str(message.header.src)
            )
        elif msg_type == "PROVIDE_ROAMING_NUMBER":
            self.process_provide_roaming_number(
                payload['msisdn'],
                str(message.header.src)
            )
        elif msg_type == "AUTHENTICATION_REQUEST":
            self.process_authentication_request(
                payload['imsi'],
                str(message.header.src)
            )
    
    def process_update_location(self, imsi: str, vlr_id: str, location: str, src_pc: str):
        subscriber = self.subscribers.get(imsi)
        if not subscriber:
            self.send_map_response(src_pc, "UPDATE_LOCATION_ACK", {
                'imsi': imsi,
                'success': False,
                'reason': "Subscriber not found"
            })
            return
        
        # Check if this is a roaming scenario
        vlr_network = self.vlr_mappings.get(vlr_id)
        is_roaming = vlr_network and vlr_network != self.network_id
        
        if is_roaming:
            # Check roaming agreement
            allowed, _ = self.check_roaming_agreement(vlr_network, 'voice')
            if not allowed:
                self.send_map_response(src_pc, "UPDATE_LOCATION_ACK", {
                    'imsi': imsi,
                    'success': False,
                    'reason': "No roaming agreement"
                })
                return
        
        # Update subscriber location
        subscriber.update_location(vlr_id, location)
        self.serving_vlrs[imsi] = vlr_id
        
        # Return authentication data
        self.send_map_response(src_pc, "UPDATE_LOCATION_ACK", {
            'imsi': imsi,
            'success': True,
            'auth_data': subscriber.authentication_data
        })
    
    def send_map_response(self, dst_pc: str, msg_type: str, content: dict):
        self.send_message(
            SS7PointCode(*map(int, dst_pc.split('.'))),
            SS7Layer.MAP,
            {'type': msg_type, **content}
        )

## Complete Network Simulation ##

class CompleteNetworkSimulator:
    def __init__(self):
        self.ss7_network = SS7Network()
        self.hlrs: Dict[str, EnhancedHLR] = {}
        self.vlrs: Dict[str, 'EnhancedVLR'] = {}
        self.stps: Dict[str, SS7Node] = {}
        
        # Setup STPs
        self.add_stp("1.0.1")
        self.add_stp("1.0.2")
        self.ss7_network.build_route_table()
    
    def add_stp(self, point_code: str):
        pc = SS7PointCode(*map(int, point_code.split('.')))
        stp = SS7Node(pc)
        self.stps[point_code] = stp
        self.ss7_network.add_node(stp)
        self.ss7_network.add_stp(point_code)
    
    def add_hlr(self, network_id: str, point_code: str) -> EnhancedHLR:
        pc = SS7PointCode(*map(int, point_code.split('.')))
        hlr = EnhancedHLR(network_id, pc)
        self.hlrs[network_id] = hlr
        self.ss7_network.add_node(hlr)
        return hlr
    
    def add_vlr(self, vlr_id: str, hlr: EnhancedHLR, point_code: str) -> 'EnhancedVLR':
        pc = SS7PointCode(*map(int, point_code.split('.')))
        vlr = EnhancedVLR(vlr_id, hlr, pc)
        self.vlrs[vlr_id] = vlr
        self.ss7_network.add_node(vlr)
        hlr.vlr_mappings[vlr_id] = hlr.network_id
        return vlr
    
    def establish_roaming(self, home_network: str, visited_network: str, 
                         services: Dict[str, dict], start_date: datetime, end_date: datetime):
        if home_network in self.hlrs:
            # Convert service dicts to RoamingService objects
            roaming_services = {
                name: RoamingService(
                    name=name,
                    allowed=svc['allowed'],
                    billing_model=BillingModel(svc['billing_model']),
                    rate=svc['rate'],
                    qos=svc.get('qos')
                )
                for name, svc in services.items()
            }
            
            self.hlrs[home_network].add_roaming_agreement(
                visited_network,
                roaming_services,
                start_date,
                end_date
            )
    
    def simulate_subscriber_movement(self, imsi: str, from_vlr: Optional[str], to_vlr: str):
        if from_vlr and from_vlr in self.vlrs:
            self.vlrs[from_vlr].subscriber_leaves_area(imsi)
        
        if to_vlr in self.vlrs:
            self.vlrs[to_vlr].subscriber_enters_area(imsi, "LA_" + to_vlr.split('_')[-1])

## Enhanced VLR Implementation ##

class EnhancedVLR(SS7Node):
    def __init__(self, vlr_id: str, hlr: EnhancedHLR, point_code: SS7PointCode):
        super().__init__(point_code)
        self.vlr_id = vlr_id
        self.hlr = hlr
        self.visitors: Dict[str, Subscriber] = {}
        self.location_areas: List[str] = []
        
        # Register MAP handler
        self.register_layer_handler(SS7Layer.MAP, self.handle_map_message)
    
    def handle_map_message(self, message: SS7Message):
        payload = message.payload
        msg_type = payload.get('type')
        
        if msg_type == "UPDATE_LOCATION_ACK":
            self.process_update_location_ack(payload)
    
    def process_update_location_ack(self, payload: dict):
        if payload['success']:
            imsi = payload['imsi']
            subscriber = self.hlr.subscribers.get(imsi)
            if subscriber:
                self.visitors[imsi] = subscriber
                print(f"Subscriber {imsi} successfully registered in VLR {self.vlr_id}")
    
    def subscriber_enters_area(self, imsi: str, location_area: str):
        if location_area not in self.location_areas:
            return False
        
        subscriber = self.hlr.subscribers.get(imsi)
        if not subscriber:
            return False
        
        # Send MAP UPDATE_LOCATION via SS7
        self.send_message(
            self.hlr.point_code,
            SS7Layer.MAP,
            {
                'type': "UPDATE_LOCATION",
                'imsi': imsi,
                'vlr_id': self.vlr_id,
                'location': location_area
            }
        )
        return True

## Usage Example ##

def full_demo():
    print("=== Complete SS7 Mobile Network with Roaming ===")
    
    # Create simulation environment
    simulator = CompleteNetworkSimulator()
    
    # Create mobile networks with HLRs
    hlr1 = simulator.add_hlr("MNO_001", "1.1.1")
    hlr2 = simulator.add_hlr("MNO_002", "1.1.2")
    
    # Create VLRs
    vlr1_1 = simulator.add_vlr("VLR_001_1", hlr1, "1.2.1")
    vlr1_2 = simulator.add_vlr("VLR_001_2", hlr1, "1.2.2")
    vlr2_1 = simulator.add_vlr("VLR_002_1", hlr2, "1.3.1")
    
    # Add location areas
    vlr1_1.add_location_area("LA_001")
    vlr1_2.add_location_area("LA_002")
    vlr2_1.add_location_area("LA_101")
    
    # Create subscribers
    subscriber1 = Subscriber("IMSI001", "1234567890", "MNO_001")
    subscriber2 = Subscriber("IMSI002", "2345678901", "MNO_001")
    subscriber3 = Subscriber("IMSI003", "3456789012", "MNO_002")
    
    # Add subscribers
    hlr1.add_subscriber(subscriber1)
    hlr1.add_subscriber(subscriber2)
    hlr2.add_subscriber(subscriber3)
    
    # Establish roaming agreements
    today = datetime.now()
    services = {
        'voice': {'allowed': True, 'billing_model': 'per_minute', 'rate': 0.25},
        'sms': {'allowed': True, 'billing_model': 'flat_rate', 'rate': 0.05},
        'data': {'allowed': True, 'billing_model': 'per_byte', 'rate': 0.0001}
    }
    simulator.establish_roaming(
        "MNO_001", "MNO_002", 
        services,
        today,
        today + timedelta(days=365)
    )
    
    # Simulate subscriber movement
    print("\n=== Subscriber Movement ===")
    simulator.simulate_subscriber_movement("IMSI001", None, "VLR_001_1")
    simulator.simulate_subscriber_movement("IMSI003", None, "VLR_002_1")
    
    # Wait for network operations
    time.sleep(1)
    
    # Simulate roaming
    print("\n=== Roaming Test ===")
    simulator.simulate_subscriber_movement("IMSI001", "VLR_001_1", "VLR_002_1")
    
    time.sleep(1)
    
    # Print final status
    print("\n=== Final Status ===")
    print("HLR 1 Subscribers:", list(hlr1.subscribers.keys()))
    print("VLR 1.1 Visitors:", list(vlr1_1.visitors.keys()))
    print("VLR 2.1 Visitors:", list(vlr2_1.visitors.keys()))

if __name__ == "__main__":
    full_demo()