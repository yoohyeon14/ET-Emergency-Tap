import os
import requests
import xml.etree.ElementTree as ET
from dotenv import load_dotenv

load_dotenv()

EGEN_API_KEY = os.getenv('EGEN_API_KEY')
BASE_URL = "http://apis.data.go.kr/B552657/ErmctInfoInqireService"

def parse_emergency_rooms(xml_text):
    """XML 응답을 파싱하여 리스트로 변환"""
    try:
        root = ET.fromstring(xml_text)
        
        items = root.findall('.//item')
        hospitals = []
        
        for item in items:
            hospital = {
                'name': item.findtext('dutyName', ''),
                'phone': item.findtext('dutyTel3', ''),
                'hpid': item.findtext('hpid', ''),
                'beds': item.findtext('hvec', '0'),
                'ct_available': item.findtext('hvctayn', 'N'),
                'mri_available': item.findtext('hvmriayn', 'N'),
                'ambulance': item.findtext('hvamyn', 'N'),
                'ventilator_child': item.findtext('hv10', 'N'),
                'incubator': item.findtext('hv11', 'N'),
            }
            hospitals.append(hospital)
        
        return hospitals
    except Exception as e:
        print(f"❌ XML 파싱 오류: {e}")
        return []

def get_emergency_room_info(stage1="서울특별시", stage2="강남구"):
    """실시간 응급실 가용병상 정보 조회"""
    url = f"{BASE_URL}/getEmrrmRltmUsefulSckbdInfoInqire"
    
    params = {
        "serviceKey": EGEN_API_KEY,
        "STAGE1": stage1,
        "STAGE2": stage2,
        "pageNo": 1,
        "numOfRows": 100
    }
    
    try:
        response = requests.get(url, params=params)
        
        if response.status_code == 200:
            hospitals = parse_emergency_rooms(response.text)
            return hospitals
        else:
            print(f"❌ Error: {response.status_code}")
            return []
            
    except Exception as e:
        print(f"❌ Exception: {e}")
        return []


if __name__ == "__main__":
    print("🔍 강남구 응급실 정보 조회 중...\n")
    
    hospitals = get_emergency_room_info("서울특별시", "강남구")
    
    print(f"✅ 검색 결과: {len(hospitals)}개 병원\n")
    
    for i, h in enumerate(hospitals[:5], 1):
        print(f"{i}. {h['name']}")
        print(f"   ☎️  {h['phone']}")
        print(f"   🛏️  병상: {h['beds']}개")
        print(f"   🏥 CT: {h['ct_available']} | 구급차: {h['ambulance']}")
        print(f"   👶 소아인공호흡기: {h['ventilator_child']} | 인큐베이터: {h['incubator']}\n")
