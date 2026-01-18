from typing import Tuple
from smartai.connection.cache_manager import ValkeyManager
from smartai.core.utils.helpers import log_message
from sqlmodel.ext.asyncio.session import AsyncSession


async def handle_session_cache(
    cache_client: ValkeyManager, 
    msisdn: str, 
    ussd_request_string: str,
    db_session: AsyncSession
    
) -> Tuple[bool, str, str]:
    """
    Handle session cache operations and return relevant values.
    
    Args:
        cache_client: Cache client instance
        msisdn: Mobile subscriber ID
        session: Database session
        ussd_request_string: Current USSD request string
        
    Returns:
        tuple: (use_session_cache, transaction_id, ussd_service_code_string)
    """
    cache_key = f"ussd_session:{msisdn}"
    use_session_cache = True
    transaction_id = None
    ussd_service_code_string = ""
    
    # Check if session exists in cache
    session_exists = await cache_client.exists_cached_results(
        session_id=msisdn, 
        cache_type=cache_key
    )

    if session_exists is False:
        use_session_cache = False
        transaction_id = None
        return use_session_cache, transaction_id, ussd_service_code_string

    # Get cached session
    cached_session = await cache_client.get_cached_results(
        session_id=msisdn, 
        cache_type=cache_key
    )

    log_message(f"Cached session: {cached_session}")

    cached_action = cached_session.get("action")
    if cached_action == "end":
        clean_session_cache = await cache_client.delete_cached_results(
            session_id=msisdn, 
            cache_type=cache_key
        )
        if clean_session_cache > 0:
            log_message(f"Session::{msisdn} cleared")
            use_session_cache = False
            transaction_id = None
            ussd_service_code_string = ""
            return use_session_cache, transaction_id, ussd_service_code_string

    else:
        # Handle existing session logic
        transaction_id = cached_session.get('session_id')
        cached_ussd_request_string = cached_session.get('ussd_request_string') or ''
        ussd_string = ""
        log_message(f"Compare session::{ussd_string}::cached:{cached_ussd_request_string}")
        # if greater use cache session
        if len(cached_ussd_request_string) >= len(ussd_string):
            """clean_session_cache = await cache_client.delete_cached_results(
                session_id=msisdn, 
                cache_type=cache_key
            )
            if clean_session_cache > 0:
                log_message(f"Session::{msisdn} cleared")
                use_session_cache = False
                transaction_id = None
                ussd_service_code_string = ""
                return use_session_cache, transaction_id, cached_ussd_request_string
            else:
            """
            use_session_cache = True
            ussd_service_code_string = cached_ussd_request_string
            return use_session_cache, transaction_id, ussd_service_code_string

    return use_session_cache, transaction_id, ussd_service_code_string