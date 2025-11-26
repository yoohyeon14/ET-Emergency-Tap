import requests
import os

KAKAO_API_KEY = os.getenv("kakao_rest_api_key")

def search_nearby_places(lat, lon, keyword, radius=5000):
    """
    카카오 로컬 API로 주변 장소 검색
    
    Args:
        lat: 위도
        lon: 경도
        keyword: 검색어 ("야간진료", "병원" 등)
        radius: 검색 반경 (미터)
    
    Returns:
        검색 결과 리스트
    """
    url = "https://dapi.kakao.com/v2/local/search/keyword.json"
    headers = {
        "Authorization": f"KakaoAK {KAKAO_API_KEY}"
    }
    params = {
        "query": keyword,
        "x": lon,
        "y": lat,
        "radius": radius,
        "sort": "distance",
        "category_group_code": "HP8"  # 병원
    }
    
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        
        results = []
        for place in data.get("documents", []):
            results.append({
                "name": place.get("place_name"),
                "address": place.get("road_address_name") or place.get("address_name"),
                "phone": place.get("phone", "정보없음"),
                "distance": int(place.get("distance", 0)),
                "lat": place.get("y"),
                "lon": place.get("x"),
                "category": place.get("category_name"),
                "place_url": place.get("place_url")
            })
        
        return results
        
    except Exception as e:
        print(f"카카오 검색 에러: {e}")
        return []