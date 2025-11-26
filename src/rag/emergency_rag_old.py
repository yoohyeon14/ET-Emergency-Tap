import os
from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_openai import OpenAIEmbeddings, ChatOpenAI
from langchain_community.vectorstores import FAISS
from langchain.chains import ConversationalRetrievalChain
from langchain.memory import ConversationBufferMemory
from dotenv import load_dotenv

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
        self.vectorstore.save_local("data/vectorstore")
        print("   💾 벡터 저장소 저장됨")
    
    def _create_chain(self):
        """대화형 RAG 체인 생성"""
        # LLM 설정
        llm = ChatOpenAI(
            model="gpt-4o",
            temperature=0.2
        )
        
        # 메모리 설정
        memory = ConversationBufferMemory(
            memory_key="chat_history",
            return_messages=True,
            output_key="answer"
        )
        
        # RAG 체인 생성
        self.chain = ConversationalRetrievalChain.from_llm(
            llm=llm,
            retriever=self.vectorstore.as_retriever(
                search_kwargs={"k": 5}  # 상위 5개 문서 검색
            ),
            memory=memory,
            return_source_documents=True,
            verbose=False
        )
    
    def chat(self, question: str):
        """질문에 대한 답변 생성"""
        if not self.chain:
            raise ValueError("RAG 체인이 초기화되지 않았습니다!")
        
        # 시스템 프롬프트 추가
        enhanced_question = f"""당신은 응급의료 전문 상담 AI입니다.
제공된 응급의료 가이드라인을 기반으로 정확하고 안전한 답변을 제공하세요.

규칙:
1. 생명이 위급한 증상은 즉시 119 신고를 권장하세요
2. 가이드라인에 없는 내용은 "확실하지 않으니 전문의와 상담하세요"라고 답변하세요
3. 응급처치 방법은 단계별로 명확하게 설명하세요
4. 따뜻하고 안심시키는 톤을 유지하세요

사용자 질문: {question}"""
        
        result = self.chain({"question": enhanced_question})
        
        return {
            "answer": result["answer"],
            "sources": [doc.page_content[:200] for doc in result.get("source_documents", [])]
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

# 테스트
if __name__ == "__main__":
    # RAG 시스템 초기화
    rag = EmergencyRAG()
    
    # 테스트 질문
    test_questions = [
        "가슴이 아프고 식은땀이 나요. 어떻게 해야 하나요?",
        "심폐소생술 방법을 알려주세요",
        "화상을 입었을 때 응급처치는?"
    ]
    
    for q in test_questions:
        print(f"\n❓ 질문: {q}")
        response = rag.chat(q)
        print(f"💬 답변: {response['answer']}")
        print(f"📚 출처: {len(response['sources'])}개 문서 참조")