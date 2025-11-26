from math import radians, sin, cos, sqrt, atan2

def haversine_distance(lat1, lon1, lat2, lon2):
    """
    두 지점 간 직선 거리 계산 (Haversine 공식)
    
    Args:
        lat1, lon1: 첫 번째 지점의 위도, 경도
        lat2, lon2: 두 번째 지점의 위도, 경도
    
    Returns:
        거리 (km)
    """
    R = 6371  # 지구 반지름 (km)
    
    # 라디안으로 변환
    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
    
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * atan2(sqrt(a), sqrt(1-a))
    
    return R * c

# 테스트
if __name__ == "__main__":
    # 강남역 → 삼성서울병원
    gangnam_lat = 37.498095
    gangnam_lon = 127.027610
    
    samsung_lat = 37.488304
    samsung_lon = 127.085594
    
    dist = haversine_distance(gangnam_lat, gangnam_lon, samsung_lat, samsung_lon)
    
    print(f"📏 강남역 → 삼성서울병원")
    print(f"   직선 거리: {dist:.2f}km")