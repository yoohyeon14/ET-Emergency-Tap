import os
from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_openai import OpenAIEmbeddings, ChatOpenAI
from langchain_community.vectorstores import FAISS
from langchain.chains import ConversationalRetrievalChain
from langchain.memory import ConversationBufferMemory
from dotenv import load_dotenv
import json

load_dotenv()

class EmergencyRAG:
    def __init__(self, docs_path="data/guidelines"):
        """응급의료 RAG 시스템 초기화"""
        self.docs_path = docs_path
        self.vectorstore = None
        self.chain = None
        
        # OpenAI API 키 확인
        if not os.getenv("OPENAI_API_KEY"):
            raise ValueError("OPENAI_API_KEY가 .env 파일에 없습니다!")
        
        print("🔄 RAG 시스템 초기화 중...")
        self._load_documents()
        self._create_chain()
        print("✅ RAG 시스템 준비 완료!")
    
    def _load_documents(self):
        """문서 로드 및 벡터화"""
        print(f"📚 문서 로드 중: {self.docs_path}")
        
        # PDF 파일 로드
        loader = DirectoryLoader(
            self.docs_path,
            glob="**/*.pdf",
            loader_cls=PyPDFLoader
        )
        documents = loader.load()
        print(f"   ✅ {len(documents)} 페이지 로드됨")
        
        # 텍스트 분할
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200,
            length_function=len
        )
        chunks = text_splitter.split_documents(documents)
        print(f"   ✅ {len(chunks)} 청크로 분할됨")
        
        # 임베딩 및 벡터 저장소 생성
        print("   🔄 벡터화 중... (1-2분 소요)")
        embeddings = OpenAIEmbeddings(
            model="text-embedding-3-large"
        )
        self.vectorstore = FAISS.from_documents(chunks, embeddings)
        print("   ✅ 벡터 저장소 생성 완료!")
        
        # 로컬에 저장 (다음 실행 시 빠르게)
        os.makedirs("data/vectorstore", exist_ok=True)
        self.vectorstore.save_local("data/vectorstore")
        print("   💾 벡터 저장소 저장됨")
    
    def _create_chain(self):
        """대화형 RAG 체인 생성"""
        llm = ChatOpenAI(
            model="gpt-4o",
            temperature=0.2
        )
        
        memory = ConversationBufferMemory(
            memory_key="chat_history",
            return_messages=True,
            output_key="answer"
        )
        
        self.chain = ConversationalRetrievalChain.from_llm(
            llm=llm,
            retriever=self.vectorstore.as_retriever(
                search_kwargs={"k": 5}
            ),
            memory=memory,
            return_source_documents=True,
            verbose=False
        )
    
    def analyze_symptom(self, symptom_text: str):
        """
        증상 분석 및 신호등 분류
        
        Returns:
        {
            "level": "RED" | "YELLOW" | "GREEN",
            "reason": "판단 근거",
            "recommendation": "권장 사항",
            "department": "전문 진료과" or null
        }
        """
        prompt = f"""당신은 응급의료 트리아지 전문가입니다.
사용자의 증상을 분석하고 다음 3가지 중 하나로 분류하세요:

🔴 RED (응급): 생명 위협, 즉시 응급실
- 심근경색, 뇌졸중, 의식불명, 심한 호흡곤란, 대량 출혈 등
- 골든타임이 중요한 상황

🟡 YELLOW (비상진료): 빠른 치료 필요, 야간진료
- 고열(39도 이상), 골절 의심, 심한 통증, 지속적 구토 등
- 위급하지는 않지만 당일 치료 필요

🟢 GREEN (일상 의료): 예방/관리/검진
- 예방접종, 건강검진, 가벼운 감기, 만성질환 관리 등
- 예약 후 방문 가능

사용자 증상: {symptom_text}

반드시 다음 JSON 형식으로만 응답하세요. 다른 텍스트는 포함하지 마세요:
{{
  "level": "RED",
  "reason": "판단 근거를 명확히",
  "recommendation": "구체적인 권장 사항",
  "department": "전문 진료과" 또는 null
}}"""

        result = self.chain({"question": prompt})
        response_text = result["answer"]
        
        # JSON 추출 시도
        try:
            # 마크다운 코드 블록 제거
            response_text = response_text.replace('```json', '').replace('```', '').strip()
            
            # JSON 파싱
            parsed = json.loads(response_text)
            
            # 필수 필드 검증
            if "level" not in parsed:
                raise ValueError("level 필드 없음")
            
            return parsed
            
        except (json.JSONDecodeError, ValueError) as e:
            print(f"⚠️  JSON 파싱 실패: {e}")
            print(f"응답 내용: {response_text}")
            
            # 기본값 반환 (파싱 실패 시)
            return {
                "level": "YELLOW",
                "reason": "증상 분석 결과 비상 진료를 권장합니다",
                "recommendation": "가까운 병원을 방문하세요",
                "department": None
            }
    
    @classmethod
    def load_existing(cls):
        """저장된 벡터 저장소 로드 (빠른 시작)"""
        instance = cls.__new__(cls)
        instance.docs_path = "data/guidelines"
        
        print("📂 저장된 벡터 저장소 로드 중...")
        embeddings = OpenAIEmbeddings(model="text-embedding-3-large")
        instance.vectorstore = FAISS.load_local(
            "data/vectorstore",
            embeddings,
            allow_dangerous_deserialization=True
        )
        instance._create_chain()
        print("✅ RAG 시스템 준비 완료! (빠른 로드)")
        
        return instance
    
    def chat(self, question: str):
        """일반 대화형 질문 응답"""
        if not self.chain:
            raise ValueError("RAG 체인이 초기화되지 않았습니다!")
        
        prompt = f"""당신은 친절한 응급의료 상담 AI입니다.
사용자의 질문에 따뜻하고 정확하게 답변하세요.

규칙:
1. 생명이 위급한 증상이면 즉시 119 신고를 권장하세요
2. 의료 정보는 정확하게 전달하되, 전문의 상담을 권유하세요
3. 응급처치 방법은 단계별로 명확하게 설명하세요
4. 따뜻하고 안심시키는 톤을 유지하세요

사용자 질문: {question}"""

        try:
            result = self.chain({"question": prompt})
            return {"answer": result["answer"]}
        except Exception as e:
            return {"answer": f"죄송합니다. 오류가 발생했습니다: {str(e)}"}


# 테스트 코드
if __name__ == "__main__":
    print("="*60)
    print("🚀 E.T. RAG 시스템 테스트")
    print("="*60)
    
    # RAG 초기화
    rag = EmergencyRAG()
    
    # 테스트 케이스
    test_cases = [
        "가슴이 아프고 식은땀이 나요",
        "열이 39도이고 기침이 심해요",
        "독감 예방접종 받고 싶어요"
    ]
    
    for symptom in test_cases:
        print(f"\n{'='*60}")
        print(f"❓ 증상: {symptom}")
        print(f"{'='*60}")
        
        result = rag.analyze_symptom(symptom)
        
        level_emoji = {
            "RED": "🔴",
            "YELLOW": "🟡", 
            "GREEN": "🟢"
        }
        
        print(f"\n{level_emoji.get(result['level'], '⚪')} 분류: {result['level']}")
        print(f"📋 근거: {result['reason']}")
        print(f"💡 권장: {result['recommendation']}")
        if result['department']:
            print(f"🏥 진료과: {result['department']}")
    
    print(f"\n{'='*60}")
    print("✅ 테스트 완료!")
    print(f"{'='*60}")