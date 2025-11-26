import os
import requests
from dotenv import load_dotenv

load_dotenv()

KAKAO_API_KEY = os.getenv('KAKAO_REST_API_KEY')

def search_nearby_hospitals(lat, lon, radius=5000, keyword="응급실"):
    """사용자 위치 기준 주변 병원 검색"""
    url = "https://dapi.kakao.com/v2/local/search/keyword.json"
    
    headers = {"Authorization": f"KakaoAK {KAKAO_API_KEY}"}
    
    params = {
        "query": keyword,
        "x": lon,
        "y": lat,
        "radius": radius,
        "sort": "distance"
    }
    
    response = requests.get(url, headers=headers, params=params)
    
    if response.status_code == 200:
        data = response.json()
        return data.get('documents', [])
    else:
        print(f"❌ Error: {response.status_code}")
        print(f"Response: {response.text}")
        return []

if __name__ == "__main__":
    # 강남역 좌표로 테스트
    lat = 37.498095
    lon = 127.027610
    
    print("🔍 강남역 반경 5km 내 응급실 검색 중...\n")
    hospitals = search_nearby_hospitals(lat, lon, keyword="응급실")
    
    print(f"✅ 검색 결과: {len(hospitals)}개\n")
    
    for i, h in enumerate(hospitals[:5], 1):
        print(f"{i}. {h['place_name']}")
        print(f"   📍 {h['address_name']}")
        print(f"   📏 {h['distance']}m")
        print(f"   ☎️  {h.get('phone', '정보없음')}\n")