from app.services.nlp.routing import _normalize_tool_call

route = {"name": "Navi", "organization": "Tavily", "description": "Navi is an autonomous web agent/research assistant platform developed by Tavily. Designed to enhance LLM capabilities, it performs deep web searches, autonomous multi-step web browsing/navigation, content extraction, and structured information synthesis for complex queries."}

print(_normalize_tool_call(route))
