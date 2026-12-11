Real NSE website API responses recorded on 29-Sep-2026 by the india-market-mcp project
(https://github.com/kcodweb/india-market-mcp, MIT License, Copyright (c) 2026 Karan Bansal).
Used as offline test fixtures for the NSE option-chain and FII/DII parsers.

- dropdown_NIFTY.json            GET /api/NextApi/apiClient/GetQuoteApi?functionName=getOptionChainDropdown&symbol=NIFTY
- chain_NIFTY_06-Oct-2026.json   GET /api/NextApi/apiClient/GetQuoteApi?functionName=getOptionChainData&symbol=NIFTY&params=expiryDate=06-Oct-2026
- chain_RELIANCE_27-Oct-2026.json  same, symbol=RELIANCE, expiryDate=27-Oct-2026
- fiidii.json                    GET /api/fiidiiTradeReact
