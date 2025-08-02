import json
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple
from dataclasses import dataclass
import random
import hashlib
import hmac
from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes
import threading
import time

## Security Components ##

class CryptoUtils:
    @staticmethod
    def generate_authentication_vector(k: bytes, sqn: int, rand: bytes) -> dict:
        """Generate GSM authentication vector (RAND, SRES, Kc)"""
        # Simplified version - real implementations use COMP128 or MILENAGE
        concat = k + sqn.to_bytes(8, 'big') + rand
        sres = hashlib.sha1(concat).digest()[:4]
        kc = hashlib.sha1(concat).digest()[4:12]
        return {'rand': rand.hex(), 'sres': sres.hex(), 'kc': kc.hex()}
    
    @staticmethod
    def encrypt_voice(data: bytes, kc: bytes) -> bytes:
        """Simplified voice encryption using AES in CTR mode"""
        cipher = AES.new(kc, AES.MODE_CTR)
        return cipher.encrypt(data)
    
    @staticmethod
    def decrypt_voice(data: bytes, kc: bytes) -> bytes:
        """Simplified voice decryption"""
        cipher = AES.new(kc, AES.MODE_CTR)
        return cipher.decrypt(data)

## Equipment Identity Register (EIR) ##

class EIR(SS7Node):
    def __init__(self, point_code: str):
        super().__init__(point_code)
        self.white_list: Set[str] = set()  # IMEIs known to be valid
        self.black_list: Set[str] = set()  # Stolen/banned devices
        self.gray_list: Dict[str, datetime] = {}  # Suspicious devices
    
    def check_imei(self, imei: str) -> str:
        """Check IMEI status: 'white', 'black', 'gray', or 'unknown'"""
        if imei in self.white_list:
            return 'white'
        elif imei in self.black_list:
            return 'black'
        elif imei in self.gray_list:
            return 'gray'
        return 'unknown'
    
    def receive_message(self, message: SS7Message):
        if message.msg_type == "MAP_CHECK_IMEI":
            imei = message.content['imei']
            status = self.check_imei(imei)
            self.send_message(message.src, "MAP_CHECK_IMEI_ACK", {
                'imei': imei,
                'status': status
            })

## Enhanced Subscriber with Security ##

class SecureSubscriber(Subscriber):
    def __init__(self, imsi: str, msisdn: str, home_network: str, imei: str):
        super().__init__(imsi, msisdn, home_network)
        self.imei = imei  # International Mobile Equipment Identity
        self.sqn = 0  # Sequence number for authentication
        self.k = get_random_bytes(16)  # Subscriber's secret key
        self.current_kc: Optional[bytes] = None  # Current ciphering key
    
    def authenticate(self, rand: bytes) -> Tuple[bytes, bytes]:
        """Perform authentication and generate SRES, Kc"""
        self.sqn += 1
        av = CryptoUtils.generate_authentication_vector(self.k, self.sqn, rand)
        self.current_kc = bytes.fromhex(av['kc'])
        return (bytes.fromhex(av['sres']), self.current_kc)
    
    def encrypt_voice(self, data: bytes) -> bytes:
        if self.current_kc:
            return CryptoUtils.encrypt_voice(data, self.current_kc)
        raise ValueError("No encryption key available")
    
    def decrypt_voice(self, data: bytes) -> bytes:
        if self.current_kc:
            return CryptoUtils.decrypt_voice(data, self.current_kc)
        raise ValueError("No encryption key available")

## Enhanced HLR with Authentication ##

class AuthHLR(EnhancedHLR):
    def __init__(self, network_id: str, point_code: str, eir: EIR):
        super().__init__(network_id, point_code)
        self.eir = eir
    
    def receive_message(self, message: SS7Message):
        if message.msg_type == "MAP_AUTHENTICATION_REQUEST":
            imsi = message.content['imsi']
            subscriber = self.get_subscriber_by_imsi(imsi)
            if subscriber:
                # Check equipment identity
                self.send_message(self.eir.point_code, "MAP_CHECK_IMEI", {
                    'imsi': imsi,
                    'imei': subscriber.imei
                })
                # Will continue in MAP_CHECK_IMEI_ACK handler
            else:
                self.send_message(message.src, "MAP_AUTHENTICATION_REJECT", {
                    'imsi': imsi,
                    'reason': "Subscriber not found"
                })
        
        elif message.msg_type == "MAP_CHECK_IMEI_ACK":
            if message.content['status'] == 'black':
                # Reject blacklisted devices
                self.send_message(message.src, "MAP_AUTHENTICATION_REJECT", {
                    'imsi': message.content['imsi'],
                    'reason': "Device blacklisted"
                })
            else:
                # Proceed with authentication
                imsi = message.content['imsi']
                subscriber = self.get_subscriber_by_imsi(imsi)
                if subscriber:
                    rand = get_random_bytes(16)
                    sres, kc = subscriber.authenticate(rand)
                    self.send_message(message.src, "MAP_AUTHENTICATION_RESPONSE", {
                        'imsi': imsi,
                        'rand': rand.hex(),
                        'sres': sres.hex(),
                        'kc': kc.hex()
                    })
        
        else:
            super().receive_message(message)

## Enhanced VLR with Security and Call Handling ##

class SecureVLR(EnhancedVLR):
    def __init__(self, vlr_id: str, hlr: AuthHLR, point_code: str, msc_code: str):
        super().__init__(vlr_id, hlr, point_code)
        self.msc_code = msc_code  # Mobile Switching Center code
        self.call_routing_table: Dict[str, str] = {}  # MSRN -> current VLR
        self.active_calls: Dict[str, dict] = {}  # Call ID -> call info
    
    def handle_incoming_call(self, calling_party: str, called_party: str):
        """Process an incoming call request"""
        call_id = f"CALL_{random.randint(100000, 999999)}"
        
        # Check if called party is local
        subscriber = self.get_subscriber_by_msisdn(called_party)
        if subscriber:
            # Local subscriber - setup call directly
            self.active_calls[call_id] = {
                'caller': calling_party,
                'callee': called_party,
                'status': 'ringing',
                'start_time': datetime.now(),
                'encrypted': False
            }
            print(f"Call {call_id}: Ringing {called_party}")
            return call_id
        
        # Not local - request routing info from HLR
        self.send_message(self.hlr.point_code, "MAP_PROVIDE_ROAMING_NUMBER", {
            'msisdn': called_party,
            'calling_party': calling_party,
            'call_id': call_id
        })
        return call_id
    
    def receive_message(self, message: SS7Message):
        if message.msg_type == "MAP_AUTHENTICATION_RESPONSE":
            imsi = message.content['imsi']
            rand = bytes.fromhex(message.content['rand'])
            sres = bytes.fromhex(message.content['sres'])
            kc = bytes.fromhex(message.content['kc'])
            
            subscriber = self.visitors.get(imsi)
            if subscriber:
                subscriber.current_kc = kc
                print(f"Authentication successful for {imsi}")
        
        elif message.msg_type == "MAP_PROVIDE_ROAMING_NUMBER_ACK":
            call_id = message.content.get('call_id')
            if call_id and message.content['success']:
                msrn = message.content['msrn']
                self.call_routing_table[msrn] = message.content['target_vlr']
                print(f"Call {call_id}: Routed to MSRN {msrn}")
        
        elif message.msg_type == "MAP_SETUP_CALL":
            # Incoming call setup request
            called_party = message.content['called_party']
            calling_party = message.content['calling_party']
            call_id = self.handle_incoming_call(calling_party, called_party)
            self.send_message(message.src, "MAP_CALL_ACK", {
                'call_id': call_id,
                'status': 'proceeding'
            })
        
        else:
            super().receive_message(message)

## Call Manager for End-to-End Call Handling ##

class CallManager:
    def __init__(self, ss7_network: SS7Network):
        self.ss7_network = ss7_network
        self.active_calls: Dict[str, dict] = {}
    
    def initiate_call(self, calling_vlr: SecureVLR, calling_party: str, called_party: str):
        """Start a new call between two parties"""
        call_id = calling_vlr.handle_incoming_call(calling_party, called_party)
        self.active_calls[call_id] = {
            'caller': calling_party,
            'callee': called_party,
            'start_time': datetime.now(),
            'status': 'initiated'
        }
        return call_id
    
    def encrypt_call(self, call_id: str, caller: SecureSubscriber, callee: SecureSubscriber):
        """Enable encryption for a call"""
        if call_id in self.active_calls:
            if caller.current_kc and callee.current_kc:
                self.active_calls[call_id]['encrypted'] = True
                print(f"Call {call_id}: Encryption enabled")
            else:
                print(f"Call {call_id}: Cannot encrypt - missing keys")

## Complete Network Simulation ##

class CompleteMobileNetworkSimulator(MobileNetworkSimulator):
    def __init__(self):
        super().__init__()
        self.eirs: Dict[str, EIR] = {}
        self.call_manager = CallManager(self.ss7_network)
    
    def add_eir(self, point_code: str) -> EIR:
        eir = EIR(point_code)
        self.eirs[point_code] = eir
        self.ss7_network.add_node(eir)
        return eir
    
    def add_auth_hlr(self, network_id: str, point_code: str, eir: EIR) -> AuthHLR:
        hlr = AuthHLR(network_id, point_code, eir)
        self.hlrs[network_id] = hlr
        self.ss7_network.add_node(hlr)
        return hlr
    
    def add_secure_vlr(self, vlr_id: str, hlr: AuthHLR, point_code: str, msc_code: str) -> SecureVLR:
        vlr = SecureVLR(vlr_id, hlr, point_code, msc_code)
        self.vlrs[vlr_id] = vlr
        self.ss7_network.add_node(vlr)
        hlr.vlr_mappings[vlr_id] = hlr.network_id
        return vlr
    
    def simulate_call(self, caller_msisdn: str, callee_msisdn: str):
        """Simulate a call between two subscribers"""
        # Find which VLR the caller is in
        caller_vlr = None
        for vlr in self.vlrs.values():
            if vlr.get_subscriber_by_msisdn(caller_msisdn):
                caller_vlr = vlr
                break
        
        if caller_vlr:
            call_id = self.call_manager.initiate_call(caller_vlr, caller_msisdn, callee_msisdn)
            
            # Simulate encryption if both parties have keys
            caller_sub = caller_vlr.get_subscriber_by_msisdn(caller_msisdn)
            callee_sub = None
            for vlr in self.vlrs.values():
                if sub := vlr.get_subscriber_by_msisdn(callee_msisdn):
                    callee_sub = sub
                    break
            
            if caller_sub and callee_sub and caller_sub.current_kc and callee_sub.current_kc:
                self.call_manager.encrypt_call(call_id, caller_sub, callee_sub)
            
            return call_id
        return None

## Usage Example with All Features ##

def full_demo():
    print("=== Complete Mobile Network Simulation ===")
    
    # Create simulation environment
    simulator = CompleteMobileNetworkSimulator()
    
    # Create EIR
    eir1 = simulator.add_eir("1.4.1")
    
    # Create mobile networks with HLRs
    hlr1 = simulator.add_auth_hlr("MNO_001", "1.1.1", eir1)
    hlr2 = simulator.add_auth_hlr("MNO_002", "1.1.2", eir1)
    
    # Add some IMEIs to EIR
    eir1.white_list.update(["IMEI_001", "IMEI_002", "IMEI_003"])
    eir1.black_list.add("IMEI_STOLEN")
    
    # Create VLRs for each network
    vlr1_1 = simulator.add_secure_vlr("VLR_001_1", hlr1, "1.2.1", "MSC_001")
    vlr1_2 = simulator.add_secure_vlr("VLR_001_2", hlr1, "1.2.2", "MSC_002")
    vlr2_1 = simulator.add_secure_vlr("VLR_002_1", hlr2, "1.3.1", "MSC_101")
    
    # Add location areas
    vlr1_1.add_location_area("LA_001")
    vlr1_2.add_location_area("LA_002")
    vlr2_1.add_location_area("LA_101")
    
    # Create secure subscribers
    subscriber1 = SecureSubscriber("IMSI001", "1234567890", "MNO_001", "IMEI_001")
    subscriber2 = SecureSubscriber("IMSI002", "2345678901", "MNO_001", "IMEI_002")
    subscriber3 = SecureSubscriber("IMSI003", "3456789012", "MNO_002", "IMEI_003")
    blacklisted_sub = SecureSubscriber("IMSI004", "4567890123", "MNO_001", "IMEI_STOLEN")
    
    # Add subscribers
    hlr1.add_subscriber(subscriber1)
    hlr1.add_subscriber(subscriber2)
    hlr1.add_subscriber(blacklisted_sub)
    hlr2.add_subscriber(subscriber3)
    
    # Establish roaming
    simulator.establish_roaming("MNO_001", "MNO_002", {'voice', 'sms', 'data'}, 0.25)
    simulator.establish_roaming("MNO_002", "MNO_001", {'voice', 'sms'}, 0.30)
    
    # Simulate subscriber movement and authentication
    print("\n=== Subscriber Movement ===")
    simulator.simulate_subscriber_movement("IMSI001", None, "VLR_001_1")
    simulator.simulate_subscriber_movement("IMSI003", None, "VLR_002_1")
    
    # Try to register blacklisted device
    print("\n=== Blacklist Test ===")
    simulator.simulate_subscriber_movement("IMSI004", None, "VLR_001_2")
    
    # Wait for network operations
    time.sleep(1)
    
    # Simulate calls
    print("\n=== Call Simulation ===")
    print("Local call within same VLR:")
    simulator.simulate_call("1234567890", "2345678901")
    
    print("\nRoaming call to different network:")
    simulator.simulate_call("1234567890", "3456789012")
    
    time.sleep(1)
    
    # Print final status
    print("\n=== Final Status ===")
    print("HLR 1 Subscribers:", list(hlr1.subscribers.keys()))
    print("VLR 1.1 Visitors:", list(vlr1_1.visitors.keys()))
    print("VLR 2.1 Visitors:", list(vlr2_1.visitors.keys()))
    print("Active Calls:", simulator.call_manager.active_calls.keys())

if __name__ == "__main__":
    full_demo()