"""
E.T. Emergency Tap - MCP Server
Claude Desktop에서 응급실 검색 & AI 트리아지 사용 가능!
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

# API 함수 임포트
try:
    from api.hospital_matcher import match_hospitals
    from api.kakao_search import search_nearby_places
    from api.egen_api import get_emergency_room_info
    HOSPITAL_API_AVAILABLE = True
except ImportError as e:
    print(f"Warning: Hospital API not available: {e}", file=sys.stderr)
    HOSPITAL_API_AVAILABLE = False

# RAG 시스템
rag_system = None
try:
    from rag.emergency_rag import EmergencyRAG
    rag_system = EmergencyRAG.load_existing()
    RAG_AVAILABLE = True
except Exception as e:
    print(f"Warning: RAG system not available: {e}", file=sys.stderr)
    RAG_AVAILABLE = False

server = Server("et-emergency")


@server.list_tools()
async def list_tools():
    tools = []
    
    tools.append(Tool(
        name="search_emergency_rooms",
        description="""주변 응급실을 검색하고 실시간 병상 정보를 조회합니다.
사용 예시: "강남역 근처 응급실 찾아줘", "서울 강남구 응급실 병상 현황"
반환 정보: 병원명, 주소, 거리, 전화번호, 실시간 병상 수""",
        inputSchema={
            "type": "object",
            "properties": {
                "lat": {"type": "number", "description": "위도", "default": 37.498095},
                "lon": {"type": "number", "description": "경도", "default": 127.027610},
                "stage1": {"type": "string", "description": "시/도", "default": "서울특별시"},
                "stage2": {"type": "string", "description": "구/군", "default": "강남구"},
                "search_type": {"type": "string", "enum": ["emergency", "urgent", "normal"], "default": "emergency"}
            }
        }
    ))
    
    tools.append(Tool(
        name="analyze_symptom",
        description="""AI가 증상을 분석하여 응급 등급을 판단합니다.
사용 예시: "가슴이 아프고 숨이 차요", "열이 38도이고 기침이 나요"
반환 정보: 응급 등급 (RED/YELLOW/GREEN), 판단 근거, 권장 사항, 추천 진료과""",
        inputSchema={
            "type": "object",
            "properties": {
                "symptom": {"type": "string", "description": "환자의 증상 설명"}
            },
            "required": ["symptom"]
        }
    ))
    
    tools.append(Tool(
        name="get_realtime_beds",
        description="""특정 지역의 실시간 응급실 병상 현황을 조회합니다.
사용 예시: "서울 강남구 응급실 병상 현황"
반환 정보: 병원별 실시간 가용 병상 수""",
        inputSchema={
            "type": "object",
            "properties": {
                "stage1": {"type": "string", "default": "서울특별시"},
                "stage2": {"type": "string", "default": "강남구"}
            }
        }
    ))
    
    return tools


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    if name == "search_emergency_rooms":
        return await search_emergency_rooms_handler(arguments)
    elif name == "analyze_symptom":
        return await analyze_symptom_handler(arguments)
    elif name == "get_realtime_beds":
        return await get_realtime_beds_handler(arguments)
    else:
        return [TextContent(type="text", text=f"알 수 없는 도구: {name}")]


async def search_emergency_rooms_handler(args: dict):
    if not HOSPITAL_API_AVAILABLE:
        return [TextContent(type="text", text="❌ 병원 검색 API를 사용할 수 없습니다.")]
    
    lat = args.get("lat", 37.498095)
    lon = args.get("lon", 127.027610)
    stage1 = args.get("stage1", "서울특별시")
    stage2 = args.get("stage2", "강남구")
    search_type = args.get("search_type", "emergency")
    
    try:
        if search_type == "emergency":
            results = match_hospitals(lat, lon, stage1, stage2)
        elif search_type == "urgent":
            results = search_nearby_places(lat, lon, "야간진료 병원")
        else:
            results = search_nearby_places(lat, lon, "병원")
        
        if not results:
            return [TextContent(type="text", text="검색 결과가 없습니다.")]
        
        output = f"🏥 **{stage1} {stage2} 응급실 검색 결과**\n\n"
        
        for i, h in enumerate(results[:5], 1):
            name = h.get('kakao_name') or h.get('name') or h.get('place_name', '병원')
            address = h.get('address') or h.get('address_name', '주소 정보 없음')
            phone = h.get('phone', '전화번호 없음')
            distance = h.get('distance', 0)
            distance_km = distance / 1000 if distance else 0
            
            output += f"**{i}. {name}**\n"
            output += f"   📍 {address}\n"
            output += f"   📏 {distance_km:.1f}km\n"
            output += f"   📞 {phone}\n"
            
            if search_type == "emergency":
                beds = int(h.get('beds', 0))
                if beds < 0:
                    output += f"   🛏️ **포화** ({abs(beds)}명 대기)\n"
                elif beds == 0:
                    output += f"   🛏️ **만석**\n"
                else:
                    output += f"   🛏️ {beds}개 병상 가용\n"
            output += "\n"
        
        return [TextContent(type="text", text=output)]
    except Exception as e:
        return [TextContent(type="text", text=f"❌ 검색 오류: {str(e)}")]


async def analyze_symptom_handler(args: dict):
    symptom = args.get("symptom", "")
    if not symptom:
        return [TextContent(type="text", text="❌ 증상을 입력해주세요.")]
    
    if not RAG_AVAILABLE or rag_system is None:
        return await simple_triage(symptom)
    
    try:
        result = rag_system.analyze_symptom(symptom)
        level = result.get('level', 'GREEN')
        level_emoji = {'RED': '🔴', 'YELLOW': '🟡', 'GREEN': '🟢'}.get(level, '⚪')
        level_text = {'RED': '응급 (즉시 119)', 'YELLOW': '비상 (빠른 진료)', 'GREEN': '일반'}.get(level, '?')
        
        first_aid = get_first_aid_guide(symptom, level)
        
        output = f"## 🤖 AI 증상 분석 결과\n\n"
        output += f"**입력 증상:** {symptom}\n\n"
        output += f"### {level_emoji} 응급 등급: {level_text}\n\n"
        
        if level == 'RED':
            output += "⚠️ **즉시 119에 신고하세요!**\n\n"
        
        output += f"**📋 판단 근거:**\n{result.get('reason', '정보 없음')}\n\n"
        output += f"**💡 권장 사항:**\n{result.get('recommendation', '정보 없음')}\n\n"
        output += f"**🏥 추천 진료과:**\n{result.get('department', '정보 없음')}\n\n"
        
        if first_aid:
            output += f"**🚑 이동 중 대처 방법:**\n{first_aid}\n"
        
        return [TextContent(type="text", text=output)]
    except Exception as e:
        return [TextContent(type="text", text=f"❌ 분석 오류: {str(e)}")]


async def simple_triage(symptom: str):
    symptom_lower = symptom.lower()
    red_keywords = ['가슴', '흉통', '호흡곤란', '숨', '의식', '마비', '심장', '출혈']
    yellow_keywords = ['열', '고열', '두통', '복통', '구토', '설사', '골절', '화상']
    
    level = 'GREEN'
    for kw in red_keywords:
        if kw in symptom_lower:
            level = 'RED'
            break
    if level != 'RED':
        for kw in yellow_keywords:
            if kw in symptom_lower:
                level = 'YELLOW'
                break
    
    level_emoji = {'RED': '🔴', 'YELLOW': '🟡', 'GREEN': '🟢'}[level]
    level_text = {'RED': '응급 (즉시 119)', 'YELLOW': '비상', 'GREEN': '일반'}[level]
    
    output = f"## 🤖 AI 증상 분석 (간이)\n\n**증상:** {symptom}\n\n### {level_emoji} {level_text}\n"
    if level == 'RED':
        output += "\n⚠️ **즉시 119에 신고하세요!**\n"
    return [TextContent(type="text", text=output)]


async def get_realtime_beds_handler(args: dict):
    if not HOSPITAL_API_AVAILABLE:
        return [TextContent(type="text", text="❌ 병상 조회 API 불가")]
    
    stage1 = args.get("stage1", "서울특별시")
    stage2 = args.get("stage2", "강남구")
    
    try:
        hospitals = get_emergency_room_info(stage1, stage2)
        if not hospitals:
            return [TextContent(type="text", text="검색 결과 없음")]
        
        output = f"🛏️ **{stage1} {stage2} 실시간 병상 현황**\n\n"
        for h in hospitals:
            name = h.get('name', '병원')
            beds = int(h.get('beds', 0))
            phone = h.get('phone', '')
            
            if beds < 0:
                status = f"🔴 포화 ({abs(beds)}명 대기)"
            elif beds == 0:
                status = "🟠 만석"
            elif beds <= 5:
                status = f"🟡 {beds}개 (주의)"
            else:
                status = f"🟢 {beds}개 (여유)"
            
            output += f"• **{name}**: {status}\n"
            if phone:
                output += f"  📞 {phone}\n"
        
        return [TextContent(type="text", text=output)]
    except Exception as e:
        return [TextContent(type="text", text=f"❌ 조회 오류: {str(e)}")]


def get_first_aid_guide(symptom: str, level: str) -> str:
    guides = {
        'RED': {
            '가슴': '• 환자를 눕히고 옷 느슨하게\n• 의식 확인, 119 대기\n• CPR 준비',
            '호흡': '• 상체 세워 앉히기\n• 옷 풀기, 환기',
            'default': '• 환자 안정\n• 의식/호흡 확인\n• 119 지시 따르기'
        },
        'YELLOW': {'default': '• 안정 취하기\n• 증상 관찰\n• 악화 시 119'},
        'GREEN': {'default': '• 휴식\n• 수분 섭취\n• 지속 시 병원'}
    }
    level_guides = guides.get(level, guides['GREEN'])
    for keyword, guide in level_guides.items():
        if keyword != 'default' and keyword in symptom:
            return guide
    return level_guides.get('default', '')


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
