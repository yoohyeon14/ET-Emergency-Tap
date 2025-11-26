# -*- coding: utf-8 -*-
from flask import Flask, request, jsonify, Response
from flask_cors import CORS
import sys
import os

sys.path.append('src')

from api.hospital_matcher import match_hospitals
from api.kakao_search import search_nearby_places

app = Flask(__name__)
app.config['JSON_AS_ASCII'] = False
CORS(app)

# 카카오 JavaScript 키
KAKAO_JS_KEY = "fd625000a9cc978ca7663353e2d95948"

# RAG 시스템 초기화
rag_system = None
try:
    from rag.emergency_rag import EmergencyRAG
    print("[RAG] 시스템 로드 시도 중...")
    try:
        rag_system = EmergencyRAG.load_existing()
        print("[OK] RAG 시스템 준비 완료! (기존 벡터 로드)")
    except Exception as e:
        print(f"[WARN] 저장된 벡터 로드 실패: {e}")
        print("   새로 생성 중... (2-3분 소요)")
        rag_system = EmergencyRAG()
        print("[OK] RAG 시스템 준비 완료! (새로 생성)")
except Exception as e:
    print(f"[ERR] RAG 시스템 초기화 실패: {e}")
    print("   병원 매칭 기능만 사용 가능합니다.")


# 병원 데이터 저장용
hospital_cache = []
current_search_type = 'emergency'
voice_result = {'text': '', 'timestamp': 0}

# 진료과 매핑
SYMPTOM_DEPARTMENT_MAP = {
    '가슴': ['내과', '심장내과', '응급의학과'],
    '심장': ['심장내과', '내과', '응급의학과'],
    '호흡': ['호흡기내과', '내과', '응급의학과'],
    '머리': ['신경과', '신경외과', '내과'],
    '두통': ['신경과', '내과'],
    '배': ['내과', '소화기내과', '외과'],
    '복통': ['내과', '소화기내과', '외과'],
    '뼈': ['정형외과', '외과'],
    '피부': ['피부과'],
    '눈': ['안과'],
    '귀': ['이비인후과'],
    '치아': ['치과'],
    '정신': ['정신건강의학과'],
    '소아': ['소아청소년과'],
    '여성': ['산부인과'],
}


# 캐시 저장 (5분간 유효)
import time
api_cache = {}
CACHE_DURATION = 300  # 5분

@app.route('/api/match', methods=['POST'])
def match_emergency_rooms():
    global hospital_cache, current_search_type
    
    try:
        data = request.get_json()
        
        lat = float(data.get('lat'))
        lon = float(data.get('lon'))
        stage1 = data.get('stage1', '서울특별시')
        stage2 = data.get('stage2', '강남구')
        search_type = data.get('type', 'emergency')
        department = data.get('department', '')  # 추천 진료과
        
        # 캐시 키 생성
        cache_key = f"{search_type}_{stage1}_{stage2}"
        
        # 캐시 확인
        if cache_key in api_cache:
            cached_data, cached_time = api_cache[cache_key]
            if time.time() - cached_time < CACHE_DURATION:
                print(f"[CACHE HIT] {cache_key}")
                hospital_cache = cached_data
                current_search_type = search_type
                return jsonify({
                    'success': True,
                    'type': search_type,
                    'count': len(cached_data),
                    'hospitals': cached_data
                })
        
        print(f"[API CALL] {cache_key}")
        
        if search_type == 'emergency':
            results = match_hospitals(lat, lon, stage1, stage2)
            # ✅ 병상 0 이상만 필터링!
            results = [h for h in results if int(h.get('beds', 0)) >= 0]
        elif search_type == 'urgent':
            results = search_nearby_places(lat, lon, "야간진료 병원")
            if not results:
                results = search_nearby_places(lat, lon, "24시 병원")
            # 진료과 매칭이 있으면 필터링
            if department:
                filtered = [h for h in results if department in str(h.get('category', ''))]
                if filtered:
                    results = filtered
        elif search_type == 'normal':
            results = search_nearby_places(lat, lon, "병원")
        else:
            results = []
        
        # 캐시 저장
        api_cache[cache_key] = (results, time.time())
        
        hospital_cache = results
        current_search_type = search_type
        
        return jsonify({
            'success': True,
            'type': search_type,
            'count': len(results),
            'hospitals': results
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/triage', methods=['POST'])
def triage_symptom():
    if rag_system is None:
        return jsonify({
            'success': False,
            'error': 'RAG 시스템이 초기화되지 않았습니다.'
        }), 503
    
    try:
        data = request.get_json()
        symptom = data.get('symptom')
        
        if not symptom:
            return jsonify({
                'success': False,
                'error': '증상을 입력하세요'
            }), 400
        
        result = rag_system.analyze_symptom(symptom)
        
        # 이동 중 대처 방법 추가
        first_aid = get_first_aid_guide(symptom, result.get('level', 'GREEN'))
        result['first_aid'] = first_aid
        
        return jsonify({
            'success': True,
            **result
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/chat', methods=['POST'])
def chat_with_ai():
    """MCP 도구 연동 대화형 AI 챗봇"""
    try:
        data = request.get_json()
        message = data.get('message', '').strip()
        
        if not message:
            return jsonify({
                'success': False,
                'error': '메시지를 입력하세요'
            }), 400
        
        # 의도 파악 및 도구 호출
        answer = process_chat_message(message)
        
        return jsonify({
            'success': True,
            'answer': answer
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


def process_chat_message(message):
    """메시지 의도 파악 및 MCP 도구 호출"""
    msg_lower = message.lower()
    
    # 1. 병원/응급실 검색 의도
    if any(kw in msg_lower for kw in ['병원', '응급실', '찾아', '검색', '어디', '추천']):
        return handle_hospital_search(message)
    
    # 2. 병상 조회 의도
    if any(kw in msg_lower for kw in ['병상', '자리', '여유', '몇 개', '현황']):
        return handle_bed_status()
    
    # 3. 대처법/응급처치 의도
    if any(kw in msg_lower for kw in ['대처', '어떻게', '응급처치', '뭐 해', '조치']):
        return handle_first_aid(message)
    
    # 4. 119 신고 의도
    if any(kw in msg_lower for kw in ['119', '신고', '불러', '전화']):
        return "🚨 119 긴급 신고가 필요하시면 화면 상단의 '119 긴급 신고' 버튼을 눌러주세요!\n\n지금 바로 연결해드릴까요?"
    
    # 5. 증상 분석 (기본)
    if any(kw in msg_lower for kw in ['아파', '아프', '통증', '증상', '열', '기침', '어지러', '두통', '복통', '숨', '호흡', '가슴', '배']):
        return handle_symptom_analysis(message)
    
    # 6. 인사/기타
    if any(kw in msg_lower for kw in ['안녕', '하이', 'hi', 'hello']):
        return "안녕하세요! E.T. 응급 AI 상담입니다. 🚑\n\n증상을 말씀해주시면 분석해드리고, 가까운 응급실도 찾아드릴게요.\n\n예: \"가슴이 아프고 숨이 차요\""
    
    # 7. 도움말
    if any(kw in msg_lower for kw in ['도움', '뭐 할 수', '기능', 'help']):
        return """E.T. AI 상담에서 할 수 있는 것들:

🔍 **증상 분석**: "가슴이 아파요", "열이 나요"
🏥 **병원 검색**: "근처 응급실 찾아줘"
🛏️ **병상 조회**: "병상 현황 알려줘"
🩹 **대처법**: "대처법 알려줘"
🚨 **119 신고**: "119 불러줘"

무엇이든 물어보세요!"""
    
    # 기본: 증상으로 간주하고 분석
    return handle_symptom_analysis(message)


def handle_symptom_analysis(symptom):
    """증상 분석 (트리아지)"""
    if rag_system is None:
        return "AI 시스템을 초기화하는 중입니다. 잠시만 기다려주세요."
    
    try:
        result = rag_system.analyze_symptom(symptom)
        level = result.get('level', 'GREEN')
        
        # 레벨별 이모지 및 메시지
        level_info = {
            'RED': ('🔴', '응급', '즉시 119에 신고하세요!'),
            'YELLOW': ('🟡', '비상', '가까운 병원 방문을 권장합니다.'),
            'GREEN': ('🟢', '일반', '일반 진료를 권장합니다.')
        }
        emoji, name, action = level_info.get(level, ('🟢', '일반', ''))
        
        # 응답 구성
        response = f"{emoji} **{name} 등급**으로 분석되었습니다.\n\n"
        response += f"📋 **판단 근거**: {result.get('reason', '')}\n\n"
        response += f"💡 **권장사항**: {result.get('recommendation', '')}\n\n"
        
        if result.get('department'):
            response += f"🏥 **추천 진료과**: {result.get('department')}\n\n"
        
        response += f"⚠️ {action}\n\n"
        
        # 응급이면 119 버튼 안내
        if level == 'RED':
            response += "🚨 **119 긴급 신고**가 필요하시면 위 버튼을 눌러주세요!\n\n"
        
        response += "💬 \"병원 찾아줘\" 또는 \"대처법 알려줘\"라고 말씀해주세요!"
        
        # 병상 정보도 같이 제공
        try:
            hospitals = match_hospitals(37.498095, 127.027610, "서울특별시", "강남구")
            if hospitals:
                top3 = hospitals[:3]
                response += "\n\n🏥 **가까운 응급실**:\n"
                for h in top3:
                    beds = int(h.get('beds', 0))
                    status = '🟢 여유' if beds > 5 else ('🟡 주의' if beds > 0 else '🔴 포화')
                    response += f"• {h.get('kakao_name', h.get('name', '병원'))} - {beds}병상 {status}\n"
        except:
            pass
        
        return response
        
    except Exception as e:
        return f"분석 중 오류가 발생했습니다: {str(e)}\n\n다시 시도해주세요."


def handle_hospital_search(message):
    """병원 검색"""
    try:
        # 기본 위치 (강남)
        lat, lon = 37.498095, 127.027610
        
        hospitals = match_hospitals(lat, lon, "서울특별시", "강남구")
        
        if not hospitals:
            return "주변에 응급실을 찾지 못했습니다. 😢\n\n119에 전화해서 안내받으시는 것을 권장합니다."
        
        response = "🏥 **주변 응급실 검색 결과**\n\n"
        
        for i, h in enumerate(hospitals[:5], 1):
            name = h.get('kakao_name', h.get('name', '병원'))
            beds = int(h.get('beds', 0))
            distance = h.get('distance', 0) / 1000
            phone = h.get('phone', '')
            
            # 병상 상태
            if beds <= 0:
                status = '🔴 포화'
            elif beds <= 5:
                status = f'🟡 {beds}병상 (주의)'
            else:
                status = f'🟢 {beds}병상 (여유)'
            
            response += f"**{i}. {name}**\n"
            response += f"   {status} | {distance:.1f}km"
            if phone:
                response += f" | 📞 {phone}"
            response += "\n\n"
        
        response += "💡 병원을 선택하면 카카오 내비로 길안내를 받을 수 있어요!\n"
        response += "화면 하단의 **기존 UI 탭**에서 지도를 확인하세요."
        
        return response
        
    except Exception as e:
        return f"병원 검색 중 오류가 발생했습니다: {str(e)}"


def handle_bed_status():
    """실시간 병상 현황"""
    try:
        hospitals = match_hospitals(37.498095, 127.027610, "서울특별시", "강남구")
        
        if not hospitals:
            return "병상 정보를 조회할 수 없습니다."
        
        response = "🛏️ **실시간 응급실 병상 현황** (강남구)\n\n"
        
        total_beds = 0
        for h in hospitals[:7]:
            name = h.get('kakao_name', h.get('name', '병원'))
            beds = int(h.get('beds', 0))
            total_beds += max(0, beds)
            
            if beds <= 0:
                status = '🔴 포화'
            elif beds <= 5:
                status = f'🟡 {beds}개'
            else:
                status = f'🟢 {beds}개'
            
            response += f"• **{name}**: {status}\n"
        
        response += f"\n📊 총 가용 병상: **{total_beds}개**\n"
        response += "\n💡 실시간 데이터는 국립중앙의료원 API 기준입니다."
        
        return response
        
    except Exception as e:
        return f"병상 조회 중 오류가 발생했습니다: {str(e)}"


def handle_first_aid(message):
    """이동 중 대처법"""
    msg_lower = message.lower()
    
    # 증상별 대처법
    if any(kw in msg_lower for kw in ['가슴', '심장', '흉통']):
        return """🩹 **가슴 통증 대처법**

• 환자를 편안하게 눕히고 옷을 느슨하게 해주세요
• 의식을 확인하며 119 대기
• 니트로글리세린이 있으면 혀 밑에
• 의식이 없으면 CPR 준비

⚠️ 가슴 통증은 심근경색 가능성이 있어 즉시 119 신고를 권장합니다!"""

    elif any(kw in msg_lower for kw in ['호흡', '숨', '기침']):
        return """🩹 **호흡 곤란 대처법**

• 상체를 높이 세워 앉히기
• 조이는 옷 풀어주기
• 창문 열어 환기
• 천식약이 있으면 사용

⚠️ 호흡이 힘들면 즉시 119 신고!"""

    elif any(kw in msg_lower for kw in ['출혈', '피', '상처']):
        return """🩹 **출혈 대처법**

• 깨끗한 천으로 상처 부위 압박
• 출혈 부위를 심장보다 높게
• 지혈대는 최후 수단
• 의식 계속 확인

⚠️ 출혈이 멈추지 않으면 즉시 119!"""

    elif any(kw in msg_lower for kw in ['열', '고열']):
        return """🩹 **고열 대처법**

• 미지근한 물수건으로 닦기
• 수분 충분히 섭취
• 해열제 복용 (용량 확인)
• 실내 온도 조절

⚠️ 39도 이상 지속되면 병원 방문!"""

    else:
        return """🩹 **일반 대처법**

• 환자를 안정시키고 움직이지 않게
• 의식과 호흡 계속 확인
• 119 상담원 지시 따르기
• 병원 도착까지 환자 곁 지키기

💬 구체적인 증상을 말씀해주시면 더 정확한 대처법을 알려드릴게요!
예: "가슴 통증 대처법", "호흡 곤란 대처법\""""


def get_first_aid_guide(symptom, level):
    """이동 중 대처 방법 안내"""
    guides = {
        'RED': {
            '가슴': '• 환자를 편안하게 눕히고 옷을 느슨하게\
• 의식 확인하며 119 대기\
• 니트로글리세린 있으면 혀 밑에\
• CPR 준비 (의식 없을 시)',
            '호흡': '• 상체를 높이 세워 앉히기\
• 조이는 옷 풀어주기\
• 창문 열어 환기\
• 천식약 있으면 사용',
            '출혈': '• 깨끗한 천으로 상처 압박\
• 출혈 부위를 심장보다 높게\
• 지혈대는 최후 수단\
• 의식 확인 계속',
            '의식': '• 기도 확보 (머리 젖히기)\
• 호흡 확인\
• 회복 자세로 눕히기\
• 절대 음식/물 주지 않기',
            'default': '• 환자를 안정시키고 움직이지 않게\
• 의식과 호흡 계속 확인\
• 119 상담원 지시 따르기\
• 병원 도착까지 환자 곁 지키기'
        },
        'YELLOW': {
            '열': '• 미지근한 물수건으로 닦기\
• 수분 충분히 섭취\
• 해열제 복용 (용량 확인)\
• 실내 온도 조절',
            '통증': '• 아픈 부위 고정/안정\
• 냉찜질 (부종 있을 때)\
• 무리한 움직임 자제\
• 진통제 복용 가능',
            'default': '• 무리하지 않고 안정\
• 증상 변화 관찰\
• 수분 섭취\
• 악화 시 즉시 119'
        },
        'GREEN': {
            'default': '• 충분한 휴식\
• 수분 섭취\
• 증상 지속 시 병원 방문\
• 무리한 활동 자제'
        }
    }
    
    level_guides = guides.get(level, guides['GREEN'])
    
    # 증상에 맞는 가이드 찾기
    for keyword, guide in level_guides.items():
        if keyword != 'default' and keyword in symptom:
            return guide
    
    return level_guides.get('default', '')


@app.route('/api/hospitals', methods=['GET'])
def get_hospitals():
    return jsonify({
        'success': True,
        'type': current_search_type,
        'hospitals': hospital_cache
    })


@app.route('/api/voice', methods=['POST'])
def save_voice_result():
    global voice_result
    import time
    
    data = request.get_json()
    voice_result = {
        'text': data.get('text', ''),
        'timestamp': time.time()
    }
    
    return jsonify({'success': True})


@app.route('/api/voice', methods=['GET'])
def get_voice_result():
    return jsonify({
        'success': True,
        'text': voice_result.get('text', ''),
        'timestamp': voice_result.get('timestamp', 0)
    })


@app.route('/')
@app.route('/app')
def main_app():
    """메인 응급 앱 페이지 - 모든 개선사항 포함!"""
    html = f'''
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>E.T. Emergency Tap</title>
        <script src="https://dapi.kakao.com/v2/maps/sdk.js?appkey={KAKAO_JS_KEY}"></script>
        <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;700&display=swap" rel="stylesheet">
        <style>
            * {{ margin: 0; padding: 0; box-sizing: border-box; }}
            body {{
                font-family: 'Noto Sans KR', -apple-system, sans-serif;
                background: #0f0f1a;
                min-height: 100vh;
                color: #fff;
            }}
            
            .header {{
                background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
                padding: 15px 20px;
                display: flex;
                align-items: center;
                justify-content: space-between;
                border-bottom: 1px solid rgba(255,255,255,0.1);
                position: sticky;
                top: 0;
                z-index: 1000;
            }}
            .logo {{
                display: flex;
                align-items: center;
                gap: 10px;
            }}
            .logo-icon {{
                width: 40px;
                height: 40px;
                background: linear-gradient(135deg, #e74c3c, #c0392b);
                border-radius: 10px;
                display: flex;
                align-items: center;
                justify-content: center;
                font-size: 20px;
                animation: pulse-logo 2s infinite;
            }}
            @keyframes pulse-logo {{
                0%, 100% {{ box-shadow: 0 0 0 0 rgba(231, 76, 60, 0.4); }}
                50% {{ box-shadow: 0 0 0 10px rgba(231, 76, 60, 0); }}
            }}
            .logo h1 {{ font-size: 20px; font-weight: 700; }}
            .logo span {{ font-size: 12px; opacity: 0.7; }}
            .header-time {{ font-size: 14px; opacity: 0.8; }}
            
            .main-container {{
                max-width: 600px;
                margin: 0 auto;
                padding: 20px;
            }}
            
            .section {{
                background: rgba(255,255,255,0.05);
                border-radius: 20px;
                padding: 20px;
                margin-bottom: 20px;
            }}
            .section-title {{
                font-size: 14px;
                opacity: 0.7;
                margin-bottom: 15px;
                text-transform: uppercase;
                letter-spacing: 1px;
            }}
            
            /* 119 긴급 버튼 */
            .emergency-119 {{
                display: none;
                margin-bottom: 20px;
            }}
            .emergency-119.show {{ display: block; }}
            .btn-119 {{
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 15px;
                width: 100%;
                padding: 20px;
                background: linear-gradient(135deg, #e74c3c 0%, #c0392b 100%);
                border: none;
                border-radius: 15px;
                color: white;
                font-size: 20px;
                font-weight: 700;
                cursor: pointer;
                text-decoration: none;
                animation: pulse-119 1.5s infinite;
            }}
            @keyframes pulse-119 {{
                0%, 100% {{ box-shadow: 0 0 0 0 rgba(231, 76, 60, 0.6); }}
                50% {{ box-shadow: 0 0 0 15px rgba(231, 76, 60, 0); }}
            }}
            .btn-119:hover {{ transform: scale(1.02); }}
            
            /* 신호등 */
            .traffic-lights {{
                display: flex;
                gap: 15px;
            }}
            .light-btn {{
                flex: 1;
                padding: 15px 10px;
                border-radius: 15px;
                border: 2px solid transparent;
                cursor: pointer;
                font-size: 14px;
                font-weight: 600;
                transition: all 0.3s;
                display: flex;
                flex-direction: column;
                align-items: center;
                gap: 8px;
            }}
            .light-btn .icon {{
                width: 40px;
                height: 40px;
                border-radius: 50%;
                display: flex;
                align-items: center;
                justify-content: center;
                font-size: 18px;
            }}
            .light-red {{ background: rgba(231, 76, 60, 0.2); color: #e74c3c; }}
            .light-red .icon {{ background: #e74c3c; color: white; }}
            .light-red:hover, .light-red.active {{
                background: rgba(231, 76, 60, 0.3);
                border-color: #e74c3c;
            }}
            .light-yellow {{ background: rgba(241, 196, 15, 0.2); color: #f1c40f; }}
            .light-yellow .icon {{ background: #f1c40f; color: #333; }}
            .light-yellow:hover, .light-yellow.active {{
                background: rgba(241, 196, 15, 0.3);
                border-color: #f1c40f;
            }}
            .light-green {{ background: rgba(39, 174, 96, 0.2); color: #27ae60; }}
            .light-green .icon {{ background: #27ae60; color: white; }}
            .light-green:hover, .light-green.active {{
                background: rgba(39, 174, 96, 0.3);
                border-color: #27ae60;
            }}
            
            /* 입력 */
            #voiceBtn {{
                width: 100%;
                padding: 18px;
                border: none;
                border-radius: 15px;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                color: white;
                font-size: 16px;
                font-weight: 600;
                cursor: pointer;
                margin-bottom: 12px;
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                transition: all 0.3s;
            }}
            #voiceBtn:hover {{ transform: translateY(-2px); box-shadow: 0 10px 30px rgba(102, 126, 234, 0.3); }}
            #voiceBtn.recording {{
                background: linear-gradient(135deg, #e74c3c 0%, #c0392b 100%);
                animation: pulse-btn 1s infinite;
            }}
            @keyframes pulse-btn {{
                0%, 100% {{ box-shadow: 0 0 0 0 rgba(231, 76, 60, 0.5); }}
                50% {{ box-shadow: 0 0 0 15px rgba(231, 76, 60, 0); }}
            }}
            #voiceStatus {{
                text-align: center;
                font-size: 13px;
                opacity: 0.7;
                margin-bottom: 15px;
                min-height: 20px;
            }}
            #symptomInput {{
                width: 100%;
                padding: 15px;
                border: 2px solid rgba(255,255,255,0.1);
                border-radius: 12px;
                background: rgba(255,255,255,0.05);
                color: white;
                font-size: 15px;
                margin-bottom: 12px;
            }}
            #symptomInput:focus {{ outline: none; border-color: #667eea; }}
            #symptomInput::placeholder {{ color: rgba(255,255,255,0.4); }}
            #analyzeBtn {{
                width: 100%;
                padding: 16px;
                border: none;
                border-radius: 12px;
                background: linear-gradient(135deg, #00b894, #00a884);
                color: white;
                font-size: 16px;
                font-weight: 600;
                cursor: pointer;
            }}
            #analyzeBtn:hover {{ transform: translateY(-2px); }}
            #analyzeBtn:disabled {{ background: #555; cursor: not-allowed; }}
            
            /* AI 결과 */
            .result-section {{ display: none; animation: fadeIn 0.5s; }}
            .result-section.show {{ display: block; }}
            @keyframes fadeIn {{
                from {{ opacity: 0; transform: translateY(10px); }}
                to {{ opacity: 1; transform: translateY(0); }}
            }}
            .result-header {{
                display: flex;
                align-items: center;
                gap: 10px;
                margin-bottom: 15px;
            }}
            .result-header h3 {{ font-size: 16px; }}
            .severity-badge {{
                padding: 8px 16px;
                border-radius: 20px;
                font-size: 14px;
                font-weight: 600;
            }}
            .severity-red {{ background: rgba(231, 76, 60, 0.2); color: #e74c3c; }}
            .severity-yellow {{ background: rgba(241, 196, 15, 0.2); color: #f1c40f; }}
            .severity-green {{ background: rgba(39, 174, 96, 0.2); color: #27ae60; }}
            .result-item {{
                padding: 12px;
                background: rgba(255,255,255,0.03);
                border-radius: 10px;
                margin-bottom: 10px;
            }}
            .result-item strong {{
                display: block;
                font-size: 12px;
                opacity: 0.6;
                margin-bottom: 5px;
            }}
            .result-item p {{
                font-size: 14px;
                line-height: 1.6;
                white-space: pre-line;
            }}
            
            /* 이동 중 대처 (특별 스타일) */
            .first-aid-box {{
                background: rgba(231, 76, 60, 0.1);
                border: 1px solid rgba(231, 76, 60, 0.3);
                border-radius: 12px;
                padding: 15px;
                margin-top: 15px;
            }}
            .first-aid-box.yellow {{
                background: rgba(241, 196, 15, 0.1);
                border-color: rgba(241, 196, 15, 0.3);
            }}
            .first-aid-box h4 {{
                font-size: 14px;
                margin-bottom: 10px;
                display: flex;
                align-items: center;
                gap: 8px;
            }}
            .first-aid-box p {{
                font-size: 13px;
                line-height: 1.8;
                white-space: pre-line;
            }}
            
            /* 지도 */
            .map-section {{ display: none; }}
            .map-section.show {{ display: block; }}
            .map-container {{
                position: relative;
                border-radius: 15px;
                overflow: hidden;
            }}
            #map {{ width: 100%; height: 300px; }}
            .map-overlay {{
                position: absolute;
                top: 10px;
                left: 10px;
                background: rgba(0,0,0,0.8);
                padding: 8px 15px;
                border-radius: 20px;
                font-size: 13px;
                z-index: 10;
            }}
            .map-overlay .type {{ color: #f1c40f; font-weight: 600; }}
            .map-legend {{
                display: flex;
                justify-content: center;
                gap: 15px;
                margin-top: 15px;
                flex-wrap: wrap;
            }}
            .legend-item {{
                display: flex;
                align-items: center;
                gap: 6px;
                font-size: 12px;
                opacity: 0.8;
            }}
            .legend-dot {{ width: 12px; height: 12px; border-radius: 50%; }}
            .dot-red {{ background: #e74c3c; }}
            .dot-orange {{ background: #f39c12; }}
            .dot-green {{ background: #27ae60; }}
            .dot-blue {{ background: #3498db; }}
            
            /* 병원 리스트 */
            .hospital-header {{
                display: flex;
                justify-content: space-between;
                align-items: center;
                margin-bottom: 15px;
            }}
            .hospital-count {{ font-size: 13px; opacity: 0.7; }}
            .hospital-list {{ max-height: 400px; overflow-y: auto; }}
            .hospital-card {{
                padding: 15px;
                background: rgba(255,255,255,0.05);
                border-radius: 12px;
                margin-bottom: 10px;
                cursor: pointer;
                transition: all 0.3s;
                border: 1px solid transparent;
            }}
            .hospital-card:hover {{
                background: rgba(255,255,255,0.1);
                border-color: rgba(102, 126, 234, 0.5);
            }}
            .hospital-name {{ font-weight: 600; font-size: 15px; margin-bottom: 8px; }}
            .hospital-info {{ font-size: 12px; opacity: 0.7; margin-bottom: 3px; }}
            .hospital-beds {{
                display: inline-block;
                padding: 4px 10px;
                border-radius: 10px;
                font-size: 12px;
                font-weight: 600;
                margin-top: 8px;
            }}
            .beds-red {{ background: rgba(231, 76, 60, 0.2); color: #e74c3c; }}
            .beds-orange {{ background: rgba(243, 156, 18, 0.2); color: #f39c12; }}
            .beds-green {{ background: rgba(39, 174, 96, 0.2); color: #27ae60; }}
            
            /* 병원 팝업 */
            .popup-overlay {{
                position: fixed;
                top: 0; left: 0;
                width: 100%; height: 100%;
                background: rgba(0,0,0,0.7);
                z-index: 2000;
                display: none;
                align-items: center;
                justify-content: center;
            }}
            .popup-overlay.show {{ display: flex; }}
            .popup-content {{
                background: #1a1a2e;
                padding: 25px;
                border-radius: 20px;
                max-width: 400px;
                width: 90%;
                position: relative;
                animation: popIn 0.3s;
            }}
            @keyframes popIn {{
                from {{ opacity: 0; transform: scale(0.9); }}
                to {{ opacity: 1; transform: scale(1); }}
            }}
            .popup-close {{
                position: absolute;
                top: 15px;
                right: 15px;
                background: rgba(255,255,255,0.1);
                border: none;
                color: white;
                width: 30px;
                height: 30px;
                border-radius: 50%;
                cursor: pointer;
            }}
            .popup-title {{
                font-size: 18px;
                font-weight: 700;
                margin-bottom: 15px;
                padding-right: 40px;
            }}
            .popup-info {{
                margin-bottom: 10px;
                display: flex;
                gap: 10px;
                font-size: 14px;
            }}
            .popup-info .label {{ opacity: 0.6; min-width: 50px; }}
            .popup-buttons {{
                display: flex;
                gap: 10px;
                margin-top: 20px;
            }}
            .popup-btn {{
                flex: 1;
                padding: 14px;
                border: none;
                border-radius: 12px;
                font-size: 14px;
                font-weight: 600;
                cursor: pointer;
                text-decoration: none;
                text-align: center;
                color: white;
            }}
            .popup-btn.call {{ background: linear-gradient(135deg, #00b894, #00a884); }}
            .popup-btn.navi {{ background: linear-gradient(135deg, #3498db, #2980b9); }}
            .popup-btn:hover {{ transform: translateY(-2px); }}
            
            /* 커스텀 마커 */
            .custom-marker {{
                width: 36px;
                height: 36px;
                border-radius: 50%;
                border: 3px solid white;
                box-shadow: 0 2px 10px rgba(0,0,0,0.3);
                display: flex;
                align-items: center;
                justify-content: center;
                font-size: 14px;
                font-weight: bold;
                color: white;
                cursor: pointer;
            }}
            .custom-marker:hover {{ transform: scale(1.2); }}
            .marker-red {{ background: #e74c3c; }}
            .marker-orange {{ background: #f39c12; }}
            .marker-green {{ background: #27ae60; }}
            .marker-blue {{ background: #3498db; }}
            .marker-user {{ width: 44px; height: 44px; background: #3498db; border: 4px solid white; font-size: 20px; }}
            
            .loading {{ text-align: center; padding: 30px; opacity: 0.6; }}
            .loading-spinner {{
                width: 30px; height: 30px;
                border: 3px solid rgba(255,255,255,0.1);
                border-top-color: #667eea;
                border-radius: 50%;
                animation: spin 1s linear infinite;
                margin: 0 auto 10px;
            }}
            @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
            
            /* 챗봇 UI */
            .chat-section {{
                display: none;
            }}
            .chat-section.show {{
                display: block;
            }}
            .chat-toggle {{
                width: 100%;
                padding: 15px;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                border: none;
                border-radius: 15px;
                color: white;
                font-size: 16px;
                font-weight: 600;
                cursor: pointer;
                margin-bottom: 15px;
            }}
            .chat-messages {{
                height: 350px;
                overflow-y: auto;
                padding: 15px;
                background: rgba(0,0,0,0.3);
                border-radius: 15px;
                margin-bottom: 15px;
            }}
            .chat-message {{
                margin-bottom: 15px;
                animation: fadeIn 0.3s;
            }}
            @keyframes fadeIn {{
                from {{ opacity: 0; transform: translateY(10px); }}
                to {{ opacity: 1; transform: translateY(0); }}
            }}
            .chat-message.user {{
                text-align: right;
            }}
            .chat-message.bot {{
                text-align: left;
            }}
            .chat-bubble {{
                display: inline-block;
                max-width: 85%;
                padding: 12px 16px;
                border-radius: 18px;
                font-size: 14px;
                line-height: 1.6;
                text-align: left;
                white-space: pre-wrap;
            }}
            .chat-message.user .chat-bubble {{
                background: linear-gradient(135deg, #667eea, #764ba2);
                border-bottom-right-radius: 5px;
            }}
            .chat-message.bot .chat-bubble {{
                background: rgba(255,255,255,0.15);
                border-bottom-left-radius: 5px;
            }}
            .chat-input-area {{
                display: flex;
                gap: 10px;
            }}
            #chatInput {{
                flex: 1;
                padding: 15px;
                border: 2px solid rgba(255,255,255,0.1);
                border-radius: 25px;
                background: rgba(255,255,255,0.05);
                color: white;
                font-size: 14px;
            }}
            #chatInput::placeholder {{
                color: rgba(255,255,255,0.4);
            }}
            .chat-send-btn {{
                padding: 15px 25px;
                background: linear-gradient(135deg, #00b894, #00cec9);
                border: none;
                border-radius: 25px;
                color: white;
                font-weight: 600;
                cursor: pointer;
            }}
            .chat-send-btn:disabled {{
                opacity: 0.5;
            }}
            .typing-indicator {{
                display: flex;
                gap: 5px;
                padding: 15px;
            }}
            .typing-indicator span {{
                width: 8px;
                height: 8px;
                background: rgba(255,255,255,0.5);
                border-radius: 50%;
                animation: typing 1.4s infinite;
            }}
            .typing-indicator span:nth-child(2) {{ animation-delay: 0.2s; }}
            .typing-indicator span:nth-child(3) {{ animation-delay: 0.4s; }}
            @keyframes typing {{
                0%, 100% {{ opacity: 0.3; transform: scale(0.8); }}
                50% {{ opacity: 1; transform: scale(1); }}
            }}
            
            ::-webkit-scrollbar {{ width: 6px; }}
            ::-webkit-scrollbar-track {{ background: rgba(255,255,255,0.05); }}
            ::-webkit-scrollbar-thumb {{ background: rgba(255,255,255,0.2); border-radius: 3px; }}
            
            /* 탭 버튼 */
            .tab-buttons {{
                display: flex;
                gap: 8px;
            }}
            .tab-btn {{
                padding: 10px 18px;
                border-radius: 20px;
                border: 1px solid rgba(255,255,255,0.2);
                background: transparent;
                color: white;
                cursor: pointer;
                font-size: 13px;
                font-weight: 500;
                transition: all 0.3s;
            }}
            .tab-btn:hover {{
                background: rgba(255,255,255,0.1);
            }}
            .tab-btn.active {{
                background: linear-gradient(135deg, #667eea, #764ba2);
                border-color: transparent;
            }}
            
            /* 탭 컨테이너 */
            .tab-content {{
                display: none;
            }}
            .tab-content.show {{
                display: block;
            }}
        </style>
    </head>
    <body>
        <header class="header">
            <div class="logo">
                <div class="logo-icon"></div>
                <div>
                    <h1>E.T. Emergency Tap</h1>
                    <span>AI 응급 매칭 시스템</span>
                </div>
            </div>
            <div class="tab-buttons">
                <button class="tab-btn" id="tabChat" onclick="switchTab('chat')">AI 상담</button>
                <button class="tab-btn active" id="tabClassic" onclick="switchTab('classic')">기존 UI</button>
            </div>
        </header>
        
        <div class="main-container">
            <!-- AI 채팅 탭 -->
            <div class="tab-content" id="chatContainer">
                <div class="section">
                    <div class="section-title">AI 응급 상담</div>
                    <div class="chat-messages" id="chatMessages">
                        <div class="chat-message bot">
                            <div class="chat-bubble">안녕하세요! E.T. 응급 AI 상담입니다.

증상을 말씀해주시면 분석해드리고, 가까운 응급실도 찾아드릴게요.

예: "가슴이 아프고 숨이 차요"</div>
                        </div>
                    </div>
                    <div class="chat-input-area">
                        <input type="text" id="chatInput" placeholder="증상을 입력하세요..." onkeypress="if(event.key==='Enter') sendChat()">
                        <button class="chat-send-btn" id="chatSendBtn" onclick="sendChat()">전송</button>
                    </div>
                </div>
            </div>
            
            <!-- 기존 UI 탭 -->
            <div class="tab-content show" id="classicUI">
            <!-- 119 긴급 버튼 -->
            <div class="emergency-119" id="emergency119">
                <a href="tel:119" class="btn-119">
                     119 긴급 신고
                </a>
            </div>
            
            <!-- 신호등 -->
            <div class="section">
                <div class="section-title">응급 단계 선택</div>
                <div class="traffic-lights">
                    <button class="light-btn light-red active" onclick="setType('emergency')" id="btnRed">
                        <div class="icon"></div>
                        응급
                    </button>
                    <button class="light-btn light-yellow" onclick="setType('urgent')" id="btnYellow">
                        <div class="icon">⚡</div>
                        비상
                    </button>
                    <button class="light-btn light-green" onclick="setType('normal')" id="btnGreen">
                        <div class="icon"></div>
                        일반
                    </button>
                </div>
            </div>
            
            <!-- 입력 -->
            <div class="section">
                <div class="section-title">증상 입력</div>
                <button id="voiceBtn" onclick="startVoice()">
                    음성으로 말하기
                </button>
                <p id="voiceStatus"></p>
                <input type="text" id="symptomInput" placeholder="예: 가슴이 답답하고 어지러워요">
                <button id="analyzeBtn" onclick="analyze()"> AI 분석하기</button>
            </div>
            
            <!-- AI 결과 -->
            <div class="section result-section" id="resultSection">
                <div class="result-header">
                    <h3> AI 분석 결과</h3>
                    <span id="severityBadge" class="severity-badge"></span>
                </div>
                <div class="result-item">
                    <strong> 판단 근거</strong>
                    <p id="resultReason"></p>
                </div>
                <div class="result-item">
                    <strong> 권장 사항</strong>
                    <p id="resultRecommendation"></p>
                </div>
                <div class="result-item">
                    <strong> 추천 진료과</strong>
                    <p id="resultDepartment"></p>
                </div>
                
                <!-- 이동 중 대처 방법 -->
                <div class="first-aid-box" id="firstAidBox">
                    <h4> 이동 중 대처 방법</h4>
                    <p id="firstAidContent"></p>
                </div>
            </div>
            
            <!-- 지도 -->
            <div class="section map-section" id="mapSection">
                <div class="section-title">️ 주변 병원 지도</div>
                <div class="map-container">
                    <div class="map-overlay">
                        <span class="type" id="mapType">응급</span> | <span id="mapCount">0</span>개
                    </div>
                    <div id="map"></div>
                </div>
                <div class="map-legend">
                    <div class="legend-item"><div class="legend-dot dot-red"></div> 0-5 병상</div>
                    <div class="legend-item"><div class="legend-dot dot-orange"></div> 6-10 병상</div>
                    <div class="legend-item"><div class="legend-dot dot-green"></div> 11+ 병상</div>
                    <div class="legend-item"><div class="legend-dot dot-blue"></div> 현재 위치</div>
                </div>
            </div>
            
            <!-- 병원 리스트 -->
            <div class="section">
                <div class="hospital-header">
                    <div class="section-title">주변 병원</div>
                    <span class="hospital-count">
                        <span id="searchTypeText">응급</span> <span id="hospitalCount">0</span>개
                    </span>
                </div>
                <div class="hospital-list" id="hospitalList">
                    <div class="loading">
                        <div class="loading-spinner"></div>
                        검색 중...
                    </div>
                </div>
            </div>
            </div> <!-- classicUI 닫기 -->
        </div>
        
        <!-- 병원 팝업 -->
        <div class="popup-overlay" id="popupOverlay" onclick="closePopup(event)">
            <div class="popup-content" onclick="event.stopPropagation()">
                <button class="popup-close" onclick="closePopup()">✕</button>
                <h2 class="popup-title" id="popupName"></h2>
                <div class="popup-info">
                    <span class="label"> 주소</span>
                    <span id="popupAddress"></span>
                </div>
                <div class="popup-info">
                    <span class="label"> 거리</span>
                    <span id="popupDistance"></span>
                </div>
                <div class="popup-info">
                    <span class="label"> 전화</span>
                    <span id="popupPhone"></span>
                </div>
                <div class="popup-info" id="popupBedsRow">
                    <span class="label"> 병상</span>
                    <span id="popupBeds"></span>
                </div>
                <div class="popup-buttons">
                    <a href="#" class="popup-btn call" id="popupCall"> 전화</a>
                    <a href="#" class="popup-btn navi" id="popupNavi" target="_blank">️ 길안내</a>
                </div>
            </div>
        </div>
        
        <script>
            let currentType = 'emergency';
            const LAT = 37.498095;
            const LON = 127.027610;
            let map, hospitalOverlays = [], hospitalData = {{}};
            let currentDepartment = '';
            
            // 시간 업데이트
            function updateTime() {{
                const el = document.getElementById('currentTime');
                if (!el) return;
                const now = new Date();
                el.textContent = now.toLocaleString('ko-KR', {{ 
                    month: 'short', day: 'numeric',
                    hour: '2-digit', minute: '2-digit', second: '2-digit'
                }});
            }}
            setInterval(updateTime, 1000);
            updateTime();
            
            // 지도 초기화
            function initMap() {{
                const container = document.getElementById('map');
                map = new kakao.maps.Map(container, {{
                    center: new kakao.maps.LatLng(LAT, LON),
                    level: 5
                }});
                
                new kakao.maps.CustomOverlay({{
                    position: new kakao.maps.LatLng(LAT, LON),
                    content: '<div class="custom-marker marker-user"></div>',
                    map: map,
                    yAnchor: 0.5, xAnchor: 0.5
                }});
            }}
            initMap();
            
            // 윈도우 리사이즈 시 지도 재계산
            window.addEventListener('resize', () => {{
                if (map) map.relayout();
            }});
            
            // 119 버튼 표시/숨김
            function show119(show) {{
                document.getElementById('emergency119').classList.toggle('show', show);
            }}
            
            // 신호등 변경
            function setType(type) {{
                currentType = type;
                document.querySelectorAll('.light-btn').forEach(btn => btn.classList.remove('active'));
                document.getElementById('btn' + (type === 'emergency' ? 'Red' : type === 'urgent' ? 'Yellow' : 'Green')).classList.add('active');
                
                // 응급일 때 119 버튼 표시
                show119(type === 'emergency');
                
                searchHospitals(type);
                document.getElementById('mapSection').classList.add('show');
                
                // 지도 크기 재계산 (중요!)
                setTimeout(() => {{
                    if (map) map.relayout();
                }}, 100);
            }}
            
            // 병원 검색
            async function searchHospitals(type) {{
                document.getElementById('hospitalList').innerHTML = '<div class="loading"><div class="loading-spinner"></div>검색 중...</div>';
                
                const typeText = {{ 'emergency': '응급', 'urgent': '비상', 'normal': '일반' }};
                document.getElementById('searchTypeText').textContent = typeText[type];
                document.getElementById('mapType').textContent = typeText[type];
                
                try {{
                    const response = await fetch('/api/match', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{
                            lat: LAT, lon: LON, type: type,
                            stage1: '서울특별시', stage2: '강남구',
                            department: currentDepartment
                        }})
                    }});
                    
                    const data = await response.json();
                    
                    if (data.success) {{
                        document.getElementById('hospitalCount').textContent = data.count;
                        document.getElementById('mapCount').textContent = data.count;
                        renderHospitals(data.hospitals);
                        updateMapMarkers(data.hospitals);
                    }}
                }} catch (error) {{
                    document.getElementById('hospitalList').innerHTML = '<p style="text-align:center;opacity:0.5;">오류가 발생했습니다</p>';
                }}
            }}
            
            // 병원 목록 렌더링
            function renderHospitals(hospitals) {{
                if (!hospitals || hospitals.length === 0) {{
                    document.getElementById('hospitalList').innerHTML = '<p style="text-align:center;opacity:0.5;">검색 결과가 없습니다</p>';
                    return;
                }}
                
                let html = '';
                hospitals.forEach((h, i) => {{
                    const beds = parseInt(h.beds) || 0;
                    const bedsClass = beds <= 5 ? 'beds-red' : beds <= 10 ? 'beds-orange' : 'beds-green';
                    const bedsStatus = beds <= 5 ? '⚠️ 위험' : beds <= 10 ? '⚡ 주의' : '✅ 여유';
                    const distance = ((h.distance || 0) / 1000).toFixed(1);
                    
                    // 응급일 때만 병상 정보 표시
                    const bedsHtml = currentType === 'emergency' 
                        ? `<span class="hospital-beds ${{bedsClass}}"> ${{beds}}개 ${{bedsStatus}}</span>`
                        : '';
                    
                    html += `
                        <div class="hospital-card" onclick="showHospitalDetail(${{i}})">
                            <div class="hospital-name"> ${{h.kakao_name || h.name || h.place_name || '병원'}}</div>
                            <div class="hospital-info"> ${{h.address || h.address_name || '주소 정보 없음'}}</div>
                            <div class="hospital-info"> ${{distance}}km</div>
                            ${{bedsHtml}}
                        </div>
                    `;
                    hospitalData['h' + i] = h;
                }});
                
                document.getElementById('hospitalList').innerHTML = html;
            }}
            
            // 지도 마커 업데이트
            function updateMapMarkers(hospitals) {{
                hospitalOverlays.forEach(o => o.setMap(null));
                hospitalOverlays = [];
                
                if (!hospitals) return;
                
                hospitals.forEach((h, i) => {{
                    const lat = parseFloat(h.lat || h.y), lon = parseFloat(h.lon || h.x);
                    const beds = parseInt(h.beds) || 0;
                    
                    if (lat && lon && !isNaN(lat) && !isNaN(lon)) {{
                        // 응급일 때만 병상 기준 색상, 아니면 기본 파란색
                        let markerClass, markerText;
                        if (currentType === 'emergency') {{
                            markerClass = beds <= 5 ? 'marker-red' : beds <= 10 ? 'marker-orange' : 'marker-green';
                            markerText = beds;
                        }} else {{
                            markerClass = 'marker-blue';
                            markerText = i + 1;
                        }}
                        
                        const overlay = new kakao.maps.CustomOverlay({{
                            position: new kakao.maps.LatLng(lat, lon),
                            content: `<div class="custom-marker ${{markerClass}}" onclick="showHospitalDetail(${{i}})">${{markerText}}</div>`,
                            yAnchor: 0.5, xAnchor: 0.5
                        }});
                        overlay.setMap(map);
                        hospitalOverlays.push(overlay);
                    }}
                }});
            }}
            
            // 병원 상세 + 카카오 내비 연동
            function showHospitalDetail(index) {{
                const h = hospitalData['h' + index];
                if (!h) return;
                
                const beds = parseInt(h.beds) || 0;
                const bedsStatus = beds <= 5 ? '⚠️ 위험' : beds <= 10 ? '⚡ 주의' : '✅ 여유';
                
                document.getElementById('popupName').textContent = h.kakao_name || h.name || h.place_name || '병원';
                document.getElementById('popupAddress').textContent = h.address || h.address_name || '정보 없음';
                document.getElementById('popupDistance').textContent = ((h.distance || 0) / 1000).toFixed(1) + 'km';
                document.getElementById('popupPhone').textContent = h.phone || '정보 없음';
                
                // 응급일 때만 병상 정보 표시
                if (currentType === 'emergency') {{
                    document.getElementById('popupBedsRow').style.display = 'flex';
                    document.getElementById('popupBeds').textContent = beds + '개 ' + bedsStatus;
                }} else {{
                    document.getElementById('popupBedsRow').style.display = 'none';
                }}
                
                document.getElementById('popupCall').href = 'tel:' + (h.phone || '');
                
                // 카카오맵 길안내 URL
                const destLat = h.lat || 0;
                const destLon = h.lon || 0;
                const destName = encodeURIComponent(h.kakao_name || h.name || '병원');
                const naviUrl = `https://map.kakao.com/link/to/${{destName}},${{destLat}},${{destLon}}`;
                document.getElementById('popupNavi').href = naviUrl;
                
                document.getElementById('popupOverlay').classList.add('show');
                
                if (h.lat && h.lon) {{
                    map.setCenter(new kakao.maps.LatLng(parseFloat(h.lat), parseFloat(h.lon)));
                }}
            }}
            
            function closePopup(e) {{
                if (e && e.target !== e.currentTarget) return;
                document.getElementById('popupOverlay').classList.remove('show');
            }}
            
            // 음성 인식
            function startVoice() {{
                const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
                if (!SpeechRecognition) {{ alert('Chrome 브라우저를 사용해주세요.'); return; }}
                
                const recognition = new SpeechRecognition();
                recognition.lang = 'ko-KR';
                
                const btn = document.getElementById('voiceBtn');
                const status = document.getElementById('voiceStatus');
                
                recognition.onstart = () => {{
                    status.textContent = ' 듣고 있습니다...';
                    btn.classList.add('recording');
                    btn.innerHTML = '녹음 중...';
                }};
                
                recognition.onresult = (event) => {{
                    const transcript = event.results[0][0].transcript;
                    status.textContent = '✅ 인식 완료!';
                    document.getElementById('symptomInput').value = transcript;
                    btn.classList.remove('recording');
                    btn.innerHTML = '음성으로 말하기';
                }};
                
                recognition.onerror = (event) => {{
                    status.textContent = '❌ ' + (event.error === 'not-allowed' ? '마이크 권한을 허용해주세요' : event.error);
                    btn.classList.remove('recording');
                    btn.innerHTML = '음성으로 말하기';
                }};
                
                recognition.onend = () => {{
                    btn.classList.remove('recording');
                    btn.innerHTML = '음성으로 말하기';
                }};
                
                recognition.start();
            }}
            
            // AI 분석
            async function analyze() {{
                const symptom = document.getElementById('symptomInput').value.trim();
                if (!symptom) {{ alert('증상을 입력해주세요'); return; }}
                
                const btn = document.getElementById('analyzeBtn');
                btn.disabled = true;
                btn.textContent = '분석 중...';
                
                try {{
                    const response = await fetch('/api/triage', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ symptom: symptom }})
                    }});
                    
                    const data = await response.json();
                    
                    if (data.success) {{
                        const resultSection = document.getElementById('resultSection');
                        resultSection.classList.add('show');
                        
                        const badge = document.getElementById('severityBadge');
                        const firstAidBox = document.getElementById('firstAidBox');
                        
                        if (data.level === 'RED') {{
                            badge.className = 'severity-badge severity-red';
                            badge.textContent = ' 응급';
                            firstAidBox.className = 'first-aid-box';
                            setType('emergency');
                            show119(true);
                        }} else if (data.level === 'YELLOW') {{
                            badge.className = 'severity-badge severity-yellow';
                            badge.textContent = ' 비상';
                            firstAidBox.className = 'first-aid-box yellow';
                            setType('urgent');
                        }} else {{
                            badge.className = 'severity-badge severity-green';
                            badge.textContent = ' 일반';
                            firstAidBox.className = 'first-aid-box yellow';
                            setType('normal');
                        }}
                        
                        document.getElementById('resultReason').textContent = data.reason || '';
                        document.getElementById('resultRecommendation').textContent = data.recommendation || '';
                        document.getElementById('resultDepartment').textContent = data.department || '';
                        document.getElementById('firstAidContent').textContent = data.first_aid || '';
                        
                        // 진료과 저장 (병원 검색에 활용)
                        currentDepartment = data.department || '';
                        
                        resultSection.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
                    }} else {{
                        alert('분석 실패: ' + (data.error || '알 수 없는 오류'));
                    }}
                }} catch (error) {{
                    alert('오류: ' + error.message);
                }}
                
                btn.disabled = false;
                btn.textContent = ' AI 분석하기';
            }}
            
            // 탭 전환
            function switchTab(tab) {{
                const chatContainer = document.getElementById('chatContainer');
                const classicUI = document.getElementById('classicUI');
                const tabChat = document.getElementById('tabChat');
                const tabClassic = document.getElementById('tabClassic');
                
                if (tab === 'chat') {{
                    chatContainer.classList.add('show');
                    classicUI.classList.remove('show');
                    tabChat.classList.add('active');
                    tabClassic.classList.remove('active');
                }} else {{
                    chatContainer.classList.remove('show');
                    classicUI.classList.add('show');
                    tabChat.classList.remove('active');
                    tabClassic.classList.add('active');
                    
                    // 지도 다시 그리기 (탭 전환 후)
                    setTimeout(() => {{
                        if (map) map.relayout();
                    }}, 100);
                }}
            }}
            
            // 챗봇 메시지 전송
            async function sendChat() {{
                const input = document.getElementById('chatInput');
                const message = input.value.trim();
                
                if (!message) return;
                
                const messagesDiv = document.getElementById('chatMessages');
                const sendBtn = document.getElementById('chatSendBtn');
                
                // 사용자 메시지 추가
                messagesDiv.innerHTML += `
                    <div class="chat-message user">
                        <div class="chat-bubble">${{message}}</div>
                    </div>
                `;
                
                input.value = '';
                sendBtn.disabled = true;
                
                // 로딩 표시
                const loadingId = 'loading-' + Date.now();
                messagesDiv.innerHTML += `
                    <div class="chat-message bot" id="${{loadingId}}">
                        <div class="chat-bubble">
                            <div class="typing-indicator">
                                <span></span><span></span><span></span>
                            </div>
                        </div>
                    </div>
                `;
                messagesDiv.scrollTop = messagesDiv.scrollHeight;
                
                try {{
                    const response = await fetch('/api/chat', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ message: message }})
                    }});
                    
                    const data = await response.json();
                    
                    // 로딩 제거
                    document.getElementById(loadingId).remove();
                    
                    if (data.success) {{
                        messagesDiv.innerHTML += `
                            <div class="chat-message bot">
                                <div class="chat-bubble">${{data.answer}}</div>
                            </div>
                        `;
                    }} else {{
                        messagesDiv.innerHTML += `
                            <div class="chat-message bot">
                                <div class="chat-bubble">죄송합니다. 오류가 발생했습니다: ${{data.error}}</div>
                            </div>
                        `;
                    }}
                }} catch (error) {{
                    document.getElementById(loadingId).remove();
                    messagesDiv.innerHTML += `
                        <div class="chat-message bot">
                            <div class="chat-bubble">네트워크 오류가 발생했습니다. 다시 시도해주세요.</div>
                        </div>
                    `;
                }}
                
                sendBtn.disabled = false;
                messagesDiv.scrollTop = messagesDiv.scrollHeight;
            }}
            
            // 초기 로드
            searchHospitals('emergency');
            document.getElementById('mapSection').classList.add('show');
        </script>
    </body>
    </html>
    '''
    return Response(html, content_type='text/html; charset=utf-8')


@app.route('/map')
def map_page():
    """관제용 지도"""
    html = f'''
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>E.T. 관제 지도</title>
        <script src="https://dapi.kakao.com/v2/maps/sdk.js?appkey={KAKAO_JS_KEY}"></script>
        <style>
            * {{ margin: 0; padding: 0; }}
            body {{ font-family: sans-serif; }}
            #map {{ width: 100%; height: 100vh; }}
            .custom-marker {{
                width: 36px; height: 36px; border-radius: 50%; border: 3px solid white;
                box-shadow: 0 2px 6px rgba(0,0,0,0.3); display: flex; align-items: center;
                justify-content: center; font-size: 14px; font-weight: bold; color: white; cursor: pointer;
            }}
            .marker-red {{ background: #e74c3c; }}
            .marker-orange {{ background: #f39c12; }}
            .marker-green {{ background: #27ae60; }}
            .marker-user {{ width: 44px; height: 44px; background: #3498db; font-size: 20px; }}
            .info {{ position: absolute; top: 10px; left: 50%; transform: translateX(-50%);
                background: rgba(0,0,0,0.8); color: white; padding: 10px 25px; border-radius: 25px; z-index: 10; }}
        </style>
    </head>
    <body>
        <div class="info"> E.T. 관제 | <span id="type">대기</span> | <span id="count">0</span>개</div>
        <div id="map"></div>
        <script>
            var map = new kakao.maps.Map(document.getElementById('map'), {{
                center: new kakao.maps.LatLng(37.498095, 127.027610), level: 5
            }});
            new kakao.maps.CustomOverlay({{
                position: new kakao.maps.LatLng(37.498095, 127.027610),
                content: '<div class="custom-marker marker-user"></div>',
                map: map, yAnchor: 0.5
            }});
            var overlays = [];
            function load() {{
                fetch('/api/hospitals').then(r=>r.json()).then(d => {{
                    overlays.forEach(o=>o.setMap(null)); overlays = [];
                    document.getElementById('type').textContent = {{'emergency':' 응급','urgent':' 비상','normal':' 일반'}}[d.type]||d.type;
                    document.getElementById('count').textContent = d.hospitals?d.hospitals.length:0;
                    (d.hospitals||[]).forEach(h => {{
                        var lat=parseFloat(h.lat), lon=parseFloat(h.lon), beds=parseInt(h.beds)||0;
                        if(lat&&lon) {{
                            var cls = beds<=5?'marker-red':beds<=10?'marker-orange':'marker-green';
                            var o = new kakao.maps.CustomOverlay({{
                                position: new kakao.maps.LatLng(lat,lon),
                                content: '<div class="custom-marker '+cls+'">'+beds+'</div>',
                                yAnchor: 0.5
                            }});
                            o.setMap(map); overlays.push(o);
                        }}
                    }});
                }});
            }}
            load(); setInterval(load, 3000);
        </script>
    </body>
    </html>
    '''
    return Response(html, content_type='text/html; charset=utf-8')


@app.route('/api/health')
def health_check():
    return jsonify({
        'status': 'ok',
        'features': {
            'hospital_matching': True,
            'ai_triage': rag_system is not None,
            'map': True,
            'voice': True,
            '119_call': True,
            'kakao_navi': True,
            'first_aid_guide': True
        }
    })


if __name__ == '__main__':
    print("=" * 60)
    print("[E.T.] Emergency Tap - Enhanced Version")
    print("=" * 60)
    print("[URL] http://localhost:5000")
    print("")
    print("[Features]")
    print("   - 119 긴급 신고 버튼")
    print("   - 카카오 내비 길안내")
    print("   - 이동 중 대처 방법 안내")
    print("   - 병상 필터링 (음수 제외)")
    print("=" * 60)
    
    app.run(host='0.0.0.0', port=5000, debug=True)
