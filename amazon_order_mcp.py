#!/usr/bin/env python3
"""MCP server wrapper for amazon-orders library."""

import os
import json
import importlib.util
import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from datetime import datetime
from typing import Optional, Any
from urllib.parse import urlencode

from mcp.server.fastmcp import FastMCP
from dotenv import load_dotenv
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from amazonorders.session import AmazonSession, IODefault
from amazonorders.orders import AmazonOrders

# Load .env from current directory if it exists
load_dotenv()

# Initialize MCP server. The host must be given here rather than at run time:
# FastMCP only skips its localhost-only Host header check for non-loopback binds.
mcp = FastMCP(
    name="amazon-orders",
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "8000")),
    # Tools keep no per-connection state, so clients survive a server restart.
    stateless_http=True,
)


@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(request: Request) -> PlainTextResponse:
    """Liveness probe for the HTTP transport; does not touch Amazon."""
    return PlainTextResponse("ok")

# Keep synchronous Amazon/Playwright calls off the MCP event loop. One worker
# also serializes access to the shared session and keeps browser thread affinity.
_amazon_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="amazon")


def amazon_worker_tool(fn):
    """Preserve the tool schema while running its synchronous body in a worker."""
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_amazon_worker, partial(fn, *args, **kwargs))

    return wrapped

# Global session cache
_session: Optional[AmazonSession] = None
_orders_client: Optional[AmazonOrders] = None
_pending_otp_request: bool = False
_session_domain: Optional[str] = None

# Storefronts supported by Amazon; extraction outside .com remains experimental.
AMAZON_DOMAINS = frozenset({
    "amazon.com", "amazon.co.uk", "amazon.ca", "amazon.com.au", "amazon.de",
    "amazon.fr", "amazon.it", "amazon.es", "amazon.nl", "amazon.co.jp",
    "amazon.in", "amazon.com.mx", "amazon.com.br", "amazon.ae", "amazon.sa",
    "amazon.sg", "amazon.se", "amazon.pl", "amazon.com.be", "amazon.ie",
    "amazon.co.za", "amazon.com.tr", "amazon.eg",
})


def get_amazon_domain() -> str:
    """Read the configured storefront, defaulting to Amazon.com."""
    domain = os.environ.get("AMAZON_DOMAIN", "amazon.com").strip().lower()
    if domain.startswith("www."):
        domain = domain[4:]
    if domain not in AMAZON_DOMAINS:
        raise ValueError(
            "AMAZON_DOMAIN must be an Amazon storefront hostname, "
            "for example amazon.com or amazon.co.uk (without a URL or path)."
        )
    return domain


class OTPRequiredError(Exception):
    """Raised when OTP code is needed for authentication."""
    pass


class MCPIOHandler(IODefault):
    """Custom IO handler that captures OTP prompts instead of blocking."""

    def __init__(self, otp_code: Optional[str] = None):
        self.otp_code = otp_code
        self.otp_requested = False

    def prompt(self, msg: str, type: Optional[Any] = None, **kwargs: Any) -> Any:
        # Check if this is an OTP prompt
        if "otp" in msg.lower() or "code" in msg.lower() or "verification" in msg.lower():
            self.otp_requested = True
            if self.otp_code:
                return self.otp_code
            raise OTPRequiredError("OTP_REQUIRED")
        # For other prompts, raise with the message
        raise ValueError(f"Interactive prompt required: {msg}")

    def echo(self, msg: str, **kwargs: Any) -> None:
        pass  # Suppress echo output in MCP context


def _add_browser_auth_forms(session: AmazonSession) -> None:
    """Let a headless browser answer Amazon's JavaScript challenges when the
    optional [browser] extra is installed."""
    if importlib.util.find_spec("playwright") is None:
        return

    from amazonorders.contrib.browser.playwright import (
        PlaywrightAcicForm, PlaywrightJSAuthForm,
    )

    # A local amazon-orders config.yml may already register these.
    registered = {type(form) for form in session.auth_forms}
    missing = [cls(session.config) for cls in (PlaywrightAcicForm, PlaywrightJSAuthForm)
               if cls not in registered]

    # Same position amazon-orders uses for auth_forms_classes: ahead of the two
    # trailing blocker forms, which otherwise fail the login on these pages.
    session.auth_forms[-2:-2] = missing


def get_orders_client(otp_code: Optional[str] = None, debug: bool = False) -> AmazonOrders:
    """Get or create an authenticated AmazonOrders client."""
    global _session, _orders_client, _pending_otp_request, _session_domain

    domain = get_amazon_domain()
    if (_orders_client is not None and not _pending_otp_request
            and _session_domain == domain):
        return _orders_client

    # Do not reuse a client authenticated against another marketplace.
    _orders_client = None
    _session = None
    _session_domain = None

    username = os.environ.get("AMAZON_USERNAME")
    password = os.environ.get("AMAZON_PASSWORD")
    otp_secret = os.environ.get("AMAZON_OTP_SECRET")

    if not username or not password:
        raise ValueError(
            "AMAZON_USERNAME and AMAZON_PASSWORD environment variables must be set. "
            f"Found: username={'set' if username else 'NOT SET'}, password={'set' if password else 'NOT SET'}"
        )

    io_handler = MCPIOHandler(otp_code=otp_code)

    _session = AmazonSession(
        username,
        password,
        otp_secret_key=otp_secret,
        io=io_handler,
        debug=debug,
        domain=domain,
    )

    # amazon-orders changes marketplace URLs but retains the US OpenID handle.
    # Update instance copies only, including the Referer derived from the URL.
    if domain == "amazon.co.uk":
        constants = _session.config.constants
        params = dict(constants.SIGN_IN_QUERY_PARAMS)
        params["openid.assoc_handle"] = "gbflex"
        constants.SIGN_IN_QUERY_PARAMS = params
        headers = dict(constants.BASE_HEADERS)
        headers["Referer"] = f"{constants.SIGN_IN_URL}?{urlencode(params)}"
        constants.BASE_HEADERS = headers

    _add_browser_auth_forms(_session)

    try:
        _session.login()
        _pending_otp_request = False
    except OTPRequiredError:
        _pending_otp_request = True
        raise
    except Exception as e:
        if io_handler.otp_requested:
            _pending_otp_request = True
        raise

    _orders_client = AmazonOrders(_session)
    _session_domain = domain
    return _orders_client


@mcp.tool()
@amazon_worker_tool
def amazon_login(otp_code: Optional[str] = None, debug: bool = False) -> str:
    """
    Login to Amazon. CALL THIS FIRST before using other amazon tools.
    If 2FA is enabled, you must provide the current OTP code from your authenticator app.

    Args:
        otp_code: Your current 6-digit OTP code from your authenticator app (required if 2FA is enabled).
        debug: If True, enable debug mode to see what's happening during auth.

    Returns:
        Success message or error details.
    """
    global _orders_client, _session, _pending_otp_request

    # Reset session to force re-login
    _orders_client = None
    _session = None

    try:
        get_orders_client(otp_code=otp_code, debug=debug)
        return "Successfully logged in to Amazon."
    except OTPRequiredError:
        _pending_otp_request = True
        return (
            "OTP_REQUIRED: Amazon 2FA is enabled and requires a one-time password. "
            "ASK THE USER for their current 6-digit OTP code from their authenticator app, "
            "then call amazon_login again with the otp_code parameter."
        )
    except Exception as e:
        error_msg = str(e)
        # Include full traceback for debugging
        import traceback
        tb = traceback.format_exc()

        if "Authentication attempts exhausted" in error_msg:
            return (
                f"AUTH_FAILED: Could not authenticate with Amazon.\n"
                f"OTP code provided: {'yes' if otp_code else 'no'}\n"
                f"Possible causes:\n"
                f"1. Invalid username/password in environment variables\n"
                f"2. Amazon is blocking automated login (CAPTCHA)\n"
                f"3. 2FA is required - ASK THE USER for their current 6-digit OTP code\n"
                f"\nDebug info:\n{tb if debug else error_msg}"
            )
        return f"Login failed: {error_msg}\n\nTraceback:\n{tb if debug else ''}"


def order_to_dict(order) -> dict:
    """Convert an Order object to a serializable dictionary."""
    result = {
        "order_number": order.order_number,
        "order_placed_date": str(order.order_placed_date) if order.order_placed_date else None,
        "grand_total": str(order.grand_total) if order.grand_total else None,
    }

    # Add optional fields if available
    optional_fields = [
        "subtotal", "shipping_total", "estimated_tax", "total_before_tax",
        "refund_total", "promotion_applied", "coupon_savings",
        "subscription_discount", "multibuy_discount", "amazon_discount",
        "reward_points", "gift_card", "payment_method", "payment_method_last_4"
    ]

    for field in optional_fields:
        value = getattr(order, field, None)
        if value is not None:
            result[field] = str(value)

    # Add recipient info if available
    if hasattr(order, "recipient") and order.recipient:
        result["recipient"] = {
            "name": getattr(order.recipient, "name", None),
            "address": getattr(order.recipient, "address", None),
        }

    # Add items if available
    if hasattr(order, "items") and order.items:
        result["items"] = [item_to_dict(item) for item in order.items]

    return result


def item_to_dict(item) -> dict:
    """Convert an Item object to a serializable dictionary."""
    return {
        "title": item.title,
        "price": str(item.price) if item.price else None,
        "quantity": item.quantity,
        "link": item.link,
        "seller": getattr(item.seller, "name", None) if hasattr(item, "seller") and item.seller else None,
        "condition": getattr(item, "condition", None),
    }


def _handle_auth_error(e: Exception) -> str:
    """Return a helpful error message for auth failures."""
    error_msg = str(e)
    if "OTP_REQUIRED" in error_msg or isinstance(e, OTPRequiredError):
        return (
            "NOT_LOGGED_IN: You must call amazon_login first. "
            "ASK THE USER for their current 6-digit OTP code from their authenticator app, "
            "then call amazon_login with the otp_code parameter."
        )
    if any(setting in error_msg for setting in ("AMAZON_USERNAME", "AMAZON_PASSWORD", "AMAZON_DOMAIN")):
        return f"CONFIG_ERROR: {error_msg}"
    if "Authentication attempts exhausted" in error_msg:
        return (
            "AUTH_FAILED: Call amazon_login first. If 2FA is enabled, "
            "ASK THE USER for their current 6-digit OTP code from their authenticator app."
        )
    return f"Error: {error_msg}"


@mcp.tool()
@amazon_worker_tool
def amazon_get_order_history(
    year: Optional[int] = None,
    time_filter: Optional[str] = None,
    full_details: bool = False
) -> str:
    """
    Get Amazon order history. Requires amazon_login to be called first.

    Args:
        year: Specific year to get orders from (e.g., 2024). Defaults to current year.
        time_filter: Alternative to year - use "last30" for past 30 days or "months-3" for past 3 months.
        full_details: If True, fetch additional details for each order (slower but more complete).

    Returns:
        JSON string containing list of orders with their details.
    """
    try:
        client = get_orders_client()
    except Exception as e:
        return _handle_auth_error(e)

    kwargs = {"full_details": full_details}

    if time_filter:
        kwargs["time_filter"] = time_filter
    elif year:
        kwargs["year"] = year
    else:
        kwargs["year"] = datetime.now().year

    orders = client.get_order_history(**kwargs)

    result = [order_to_dict(order) for order in orders]

    return json.dumps(result, indent=2)


@mcp.tool()
@amazon_worker_tool
def amazon_get_order(order_id: str) -> str:
    """
    Get details for a specific Amazon order. Requires amazon_login to be called first.

    Args:
        order_id: The Amazon order number (e.g., "111-1234567-1234567").

    Returns:
        JSON string containing the order details.
    """
    try:
        client = get_orders_client()
    except Exception as e:
        return _handle_auth_error(e)

    order = client.get_order(order_id)

    return json.dumps(order_to_dict(order), indent=2)


@mcp.tool()
@amazon_worker_tool
def amazon_search_orders(
    search_term: str,
    year: Optional[int] = None,
    time_filter: Optional[str] = None
) -> str:
    """
    Search Amazon orders by item title. Requires amazon_login to be called first.

    Args:
        search_term: Text to search for in item titles (case-insensitive).
        year: Specific year to search in. Defaults to current year.
        time_filter: Alternative to year - use "last30" or "months-3".

    Returns:
        JSON string containing matching orders.
    """
    try:
        client = get_orders_client()
    except Exception as e:
        return _handle_auth_error(e)

    kwargs = {"full_details": True}  # Need full details to search items

    if time_filter:
        kwargs["time_filter"] = time_filter
    elif year:
        kwargs["year"] = year
    else:
        kwargs["year"] = datetime.now().year

    orders = client.get_order_history(**kwargs)

    search_lower = search_term.lower()
    matching_orders = []

    for order in orders:
        if hasattr(order, "items") and order.items:
            for item in order.items:
                if item.title and search_lower in item.title.lower():
                    matching_orders.append(order)
                    break

    result = [order_to_dict(order) for order in matching_orders]

    return json.dumps(result, indent=2)


def main():
    """Run the MCP server over stdio, or HTTP when MCP_TRANSPORT=streamable-http."""
    mcp.run(transport=os.environ.get("MCP_TRANSPORT", "stdio"))


if __name__ == "__main__":
    main()
