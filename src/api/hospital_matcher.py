import sys
sys.path.append('src')

from api.kakao_api import search_nearby_hospitals
from api.egen_api import get_emergency_room_info

def normalize_name(name):
    """병원명 정규화"""
    remove_words = ['의과대학', '학교', '대학교', '응급실', '응급의료센터', '응급진료센터', ' ', '의료원']
    normalized = name
    for word in remove_words:
        normalized = normalized.replace(word, '')
    return normalized

def match_hospitals(user_lat, user_lon, region_stage1="서울특별시", region_stage2="강남구"):
    """Kakao + 공공 API 통합 매칭"""
    
    print("🔍 Step 1: Kakao API - 주변 병원 검색")
    
    # 여러 키워드로 검색
    all_kakao = []
    keywords = ["종합병원", "대학병원", "응급실"]
    
    for keyword in keywords:
        results = search_nearby_hospitals(user_lat, user_lon, keyword=keyword, radius=10000)
        all_kakao.extend(results)
    
    # 중복 제거
    seen = set()
    kakao_hospitals = []
    for h in all_kakao:
        if h['place_name'] not in seen:
            seen.add(h['place_name'])
            kakao_hospitals.append(h)
    
    print(f"   ✅ Kakao 결과: {len(kakao_hospitals)}개")
    
    print("\n   [Kakao 병원 목록]")
    for k in kakao_hospitals[:15]:
        print(f"   - {k['place_name']}")
    
    print("\n🔍 Step 2: 공공 API - 실시간 병상 정보")
    public_hospitals = get_emergency_room_info(region_stage1, region_stage2)
    print(f"   ✅ 공공 결과: {len(public_hospitals)}개")
    
    print("\n   [공공 API 병원 목록]")
    for p in public_hospitals:
        print(f"   - {p['name']}")
    
    print("\n🔍 Step 3: 병원명 매칭")
    matched = []
    
    for pub in public_hospitals:
        pub_normalized = normalize_name(pub['name'])
        
        print(f"\n   공공: {pub['name']}")
        print(f"   정규화: {pub_normalized}")
        
        best_match = None
        best_score = 0
        
        for kakao in kakao_hospitals:
            kakao_normalized = normalize_name(kakao['place_name'])
            
            # 포함 관계 확인
            if pub_normalized in kakao_normalized or kakao_normalized in pub_normalized:
                match_score = min(len(pub_normalized), len(kakao_normalized))
                if match_score > best_score:
                    best_score = match_score
                    best_match = kakao
                    print(f"      매칭 후보: {kakao['place_name']} (점수: {match_score})")
        
        if best_match:
            print(f"   ✅ 최종 매칭: {best_match['place_name']}")
            
            matched_hospital = {
                'name': pub['name'],
                'kakao_name': best_match['place_name'],
                'address': best_match.get('address_name', ''),
                'phone': pub['phone'],
                'distance': int(best_match.get('distance', 0)),
                'beds': pub['beds'],
                'lat': best_match.get('y', ''),
                'lon': best_match.get('x', ''),
                'ct_available': pub['ct_available'],
                'ambulance': pub['ambulance'],
                'ventilator_child': pub['ventilator_child'],
            }
            matched.append(matched_hospital)
        else:
            print(f"   ❌ 매칭 실패")
    
    matched.sort(key=lambda x: x['distance'])
    
    print(f"\n   ✅ 최종 매칭: {len(matched)}개\n")
    
    return matched

if __name__ == "__main__":
    user_lat = 37.498095
    user_lon = 127.027610
    
    print("=" * 60)
    print("🚨 E.T. 응급실 매칭 시스템 테스트")
    print("=" * 60)
    print(f"📍 현재 위치: 강남역\n")
    
    results = match_hospitals(user_lat, user_lon, "서울특별시", "강남구")
    
    print("\n" + "=" * 60)
    print("🏥 최종 매칭 결과 (거리순)")
    print("=" * 60)
    
    if len(results) == 0:
        print("\n⚠️  매칭된 병원이 없습니다.")
    else:
        for i, h in enumerate(results, 1):
            print(f"\n{i}. {h['name']}")
            print(f"   (Kakao: {h['kakao_name']})")
            print(f"   📍 {h['address']}")
            print(f"   📏 거리: {h['distance']}m ({h['distance']/1000:.1f}km)")
            print(f"   ☎️  전화: {h['phone']}")
            print(f"   🛏️  병상: {h['beds']}개")
            print(f"   🏥 CT: {h['ct_available']} | 구급차: {h['ambulance']}")
            print(f"   👶 소아: {h['ventilator_child']}")