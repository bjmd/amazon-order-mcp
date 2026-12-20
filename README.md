# Amazon Orders MCP Server

An MCP (Model Context Protocol) server that wraps the [amazon-orders](https://github.com/alexdlaird/amazon-orders) Python library, allowing AI assistants to query Amazon order history.

## Installation

```bash
git clone https://github.com/muness/amazon-order-mcp.git
cd amazon-order-mcp
pip install -e .
```

Or install dependencies directly:

```bash
pip install "mcp[cli]>=1.2.0,<2" "amazon-orders>=4.6.0,<4.7" "python-dotenv>=1.0.0"
```

## Configuration

Set your Amazon credentials as environment variables:

```bash
export AMAZON_USERNAME="your-amazon-email@example.com"
export AMAZON_PASSWORD="your-amazon-password"
# Optional; defaults to amazon.com. Use this for Amazon UK:
export AMAZON_DOMAIN="amazon.co.uk"
```

Or create a `.env` file in the project directory.

`AMAZON_DOMAIN` selects the storefront used for login and order queries. Supply a
hostname such as `amazon.co.uk`, without `https://` or a path. A leading `www.` is
accepted. The server needs `amazon-orders` 4.6 for domain-aware sessions, and is pinned
to 4.6.x, the version it's tested with. Later versions change behaviour it relies on:
4.7 reads any `AMAZON_<KEY>` environment variable as config (so `AMAZON_DOMAIN`
overrides every session's domain) and sets the UK sign-in handle itself, and 6.0
removed `IODefault`.
If the setting changes while the process is running, the next query creates a
new session for that storefront rather than reusing the previous client.

**UK support is experimental.** The underlying library officially supports only
English Amazon.com. Selecting `amazon.co.uk` routes requests to the UK site but
does not guarantee that every UK order layout can be parsed. Validate recent
orders, an older year, and item details against your Amazon account before
relying on the results.

## Claude Code / Claude Desktop Configuration

Add to your MCP config (`.mcp.json` or `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "amazon-orders": {
      "command": "python",
      "args": ["/path/to/amazon-order-mcp/amazon_order_mcp.py"],
      "env": {
        "AMAZON_USERNAME": "your-amazon-email@example.com",
        "AMAZON_PASSWORD": "your-amazon-password",
        "AMAZON_DOMAIN": "amazon.co.uk"
      }
    }
  }
}
```

## Running as a network service

Set `MCP_TRANSPORT=streamable-http` to serve MCP over HTTP at `/mcp` instead of
stdio. `MCP_HOST` (default `127.0.0.1`) and `MCP_PORT` (default `8000`) choose
the bind address, and `GET /health` is a liveness probe.

The included `Dockerfile` runs the server this way on port 8000:

```bash
docker build -t amazon-order-mcp .
docker run -d -p 8000:8000 --env-file .env \
  -v amazon-order-mcp-data:/home/app/.config/amazonorders amazon-order-mcp
```

The volume keeps the Amazon session cookies across restarts. Set
`AMAZON_OTP_SECRET` to your TOTP seed if the service should log in without
asking for a code.

The server has no authentication of its own, and it holds your Amazon
credentials. Keep it behind a reverse proxy that restricts who can reach it.

Then point a client at the URL, for example:

```bash
claude mcp add --transport http amazon-orders http://localhost:8000/mcp
```

## Available Tools

### `amazon_login`

**Call this first!** Authenticates with Amazon. Required before using other tools.

**Parameters:**
- `otp_code` (optional): Your 6-digit 2FA code from your authenticator app. Required if 2FA is enabled.
- `debug` (optional): Enable debug output.

**Example flow:**
1. Call `amazon_login()`
2. If 2FA is enabled, it returns `OTP_REQUIRED`
3. Ask user for their current OTP code
4. Call `amazon_login(otp_code="123456")`

### `amazon_get_order_history`

Get order history for a specific time period.

**Parameters:**
- `year` (optional): Specific year (e.g., 2024). Defaults to current year.
- `time_filter` (optional): Use instead of year - `"last30"` for past 30 days, `"months-3"` for past 3 months.
- `full_details` (optional): If true, fetch complete order details including items (slower).

### `amazon_get_order`

Get details for a specific order.

**Parameters:**
- `order_id` (required): The Amazon order number (e.g., `"111-1234567-1234567"`).

### `amazon_search_orders`

Search orders by item title.

**Parameters:**
- `search_term` (required): Text to search for in item titles.
- `year` (optional): Year to search in.
- `time_filter` (optional): Time filter instead of year.

## Important Notes

- **No official API**: This library scrapes Amazon's website and may break if Amazon changes their site structure.
- **Marketplace selection**: Defaults to Amazon.com. Set `AMAZON_DOMAIN=amazon.co.uk` for experimental UK access; other configured storefronts are also experimental.
- **Authentication**: Normal login and queries use HTTP requests, without a running browser. Amazon can also require JavaScript verification. Install the optional browser support (`pip install -e ".[browser]"`, then `playwright install chromium`) and the server answers those challenges in a headless browser using the upstream library's [browser challenge handling](https://amazon-orders.readthedocs.io/browser.html); the Docker image includes it. Visual CAPTCHA puzzles still cannot be solved automatically. Marketplace selection does not remove these limitations.
- **2FA required**: Most Amazon accounts have 2FA enabled. The `amazon_login` tool handles this - just provide the OTP code when prompted.
- **Rate limiting**: Be mindful of how frequently you query - Amazon may rate limit or flag suspicious activity.

## Development

Run the configuration and session-routing tests without Amazon credentials:

```bash
python -m unittest discover -s tests -v
```

```bash
# Run the server directly
python amazon_order_mcp.py

# Or via the installed script
amazon-order-mcp
```

## Acknowledgments

This project is a thin MCP wrapper around the excellent [amazon-orders](https://github.com/alexdlaird/amazon-orders) library by [Alex Laird](https://github.com/alexdlaird). All the heavy lifting of authenticating with Amazon and parsing order data is done by that library. Thank you!

## License

MIT
