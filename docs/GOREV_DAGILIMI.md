# Görev Dağılımı ve Proje Planı

**Proje:** Kitchen Agent: MCP Tabanlı Ajan Yapay Zekâ Sistemi (CSE452)
**Ekip:** Ayça Dilnaz Aktekin · Sidar Adıgüzel · Muhammed Mert Bek

> PDF kuralı: *"Her grup üyesi projeye aktif katkı vermeli"* ve *"Tüm grup üyeleri sistemin nasıl çalıştığını açıklayabilmeli."*
> Bu yüzden herkesin kendi sorumlu olduğu bir bölüm var, ama **herkes bütün sistemi anlatabilmeli** (en alttaki soru listesi).

---

## 1. Roller

### 👩‍💻 Ayça Dilnaz Aktekin: MCP Server ve Tool Tasarımı
| | |
|---|---|
| **Sorumlu dosyalar** | `server/kitchen_server.py`, `server/kitchen_logic.py`, `server/data_store.py`, `server/seed/*.json`, `tests/test_kitchen_logic.py` |
| **Sorumluluk** | 6 tool'un tasarımı, girdi doğrulama, hata mesajları, veri setleri (kiler, 27 tarif, ikame tablosu) |
| **Raporda** | "MCP Server and MCP Tools" bölümü (tool tablosu, hata tasarımı, veri) |
| **Sunumda** | Slayt 1: Problem ve çözüm |
| **Demoda** | Senaryo 7: geçersiz tarif numarası → tool hatası (❌) ve ajanın çökmeden toparlanması |
| **Puan karşılığı** | "MCP Server development and tool design" (20 puan) |

### 👨‍💻 Sidar Adıgüzel: MCP Client, LLM Entegrasyonu ve Tool Discovery
| | |
|---|---|
| **Sorumlu dosyalar** | `agent/mcp_client.py`, `agent/schema_utils.py`, `agent/llm_providers.py`, `agent/config.py`, `agent/ui.py`, `tests/test_mcp_integration.py` |
| **Sorumluluk** | Server'ı başlatma, MCP el sıkışması, `list_tools` ile keşif, `call_tool`, şema dönüşümü, Gemini/Claude katmanı, terminal arayüzü |
| **Raporda** | "Architecture" ve "Technologies and Language Model" bölümleri |
| **Sunumda** | Slayt 2: Mimari diyagramı |
| **Demoda** | Açılıştaki keşfedilen tool tablosu + `DISABLED_TOOLS` ile tool kapatıp ajanın uyum sağlaması |
| **Puan karşılığı** | "MCP Client integration and tool discovery" (16 puan) |

### 👨‍💻 Muhammed Mert Bek: Ajan Mimarisi, Testler ve Koordinasyon
| | |
|---|---|
| **Sorumlu dosyalar** | `agent/agent.py`, `main.py`, `tests/test_agent_loop.py`, `tests/scenarios.json`, `tests/run_scenarios.py`, `README.md` |
| **Sorumluluk** | Planlama adımı, ajan döngüsü, durum (state) takibi, sonlandırma, hata yönetimi, test senaryoları, repo ve teslim koordinasyonu |
| **Raporda** | "Test Scenarios and Evaluation", "Advantages and Limitations" bölümleri, raporun birleştirilmesi |
| **Sunumda** | Slayt 3: Test sonuçları ve sınırlamalar |
| **Demoda** | Senaryo 4: kalori limiti aşılınca ajanın plan değiştirmesi (ana demo) |
| **Puan karşılığı** | "Agent architecture and dynamic decision making" (20) + "Test scenarios…" (20) |

**Ortak:** Rapor (her kişi kendi bölümünü yazar, Mert birleştirir), demo provası (en az 2 kez, birlikte), "Individual contributions" bölümü bu tabloya göre yazılır.

---

## 2. Yapılacaklar Listesi

- [x] Proje iskeleti, sanal ortam, bağımlılıklar
- [x] MCP server + 6 tool + veri setleri
- [x] MCP client + tool discovery
- [x] LLM katmanı (Gemini + Claude)
- [x] Ajan döngüsü (planlama, state, sonlandırma, hata yönetimi)
- [x] Terminal arayüzü
- [x] 23 otomatik test (API anahtarı gerektirmiyor), hepsi geçiyor
- [x] 10 değerlendirme senaryosu + rapor tablosunu üreten script
- [x] Gemini API anahtarı `.env` dosyasında
- [x] Gerçek LLM ile ilk deneme: `python main.py`
- [x] `python tests/run_scenarios.py` → 9/10 başarılı (Senaryo 8 ajan `cook_recipe` yerine kullanıcıya sordu)
- [ ] GitHub reposu (public veya hocaya erişim), `.env` kesinlikle yüklenmeyecek
- [x] Rapor (PDF, 4 sayfa) → Masaüstü\CSE452_Kitchen_Agent_Teslim
- [x] Sunum (3 slayt, konuşmacı notları içinde) → aynı klasör
- [ ] Demo provası + yedek ekran kaydı (internet veya kota sorununa karşı)

---

## 3. Sunum ve Demo Akışı (toplam 5 dakika)

| Süre | Kim | Ne |
|---|---|---|
| 0:00–0:40 | Ayça | Slayt 1: Problem ("evdeki malzemeyle ne pişiririm, israf, kalori"), çözüm: gerçek veriyle çalışan ajan |
| 0:40–1:20 | Sidar | Slayt 2: Mimari: LLM, MCP client, MCP server, 6 tool, döngü |
| 1:20–1:40 | Sidar | **Demo:** `python main.py` açılışı → "Tools discovered via MCP list_tools()" tablosu |
| 1:40–3:00 | Mert | **Demo:** Senaryo 4 → plan, `search_recipes`, `calculate_nutrition` (310 kcal ✗) → 🔁 PLAN CHANGE → menemen ✓ |
| 3:00–4:10 | Ayça | **Demo:** Senaryo 7 → `calculate_nutrition(99)` ❌ hata → ajan çökmüyor, aynı çağrıyı tekrarlamıyor, kullanıcıya açıklıyor. Ardından Senaryo 6 (tool gerekmeyen soru) |
| 4:10–5:00 | Mert | Slayt 3: Test tablosu (x/10 başarılı), avantajlar, sınırlamalar |

Demo öncesi: `python scripts/reset_data.py` (veriyi sıfırla), terminal yazı boyutunu büyüt, internet bağlantısını kontrol et.
Demo günü kotayı harcama: Gemini her model için günde ~20 istek veriyor, bir ajan isteği 3–6 çağrı yiyor. Prova bir gün önce yapılsın; kota Türkiye saatiyle ~11:00'de sıfırlanır.

---

## 4. Hocanın Sorabileceği Sorular (HERKES bilmeli)

1. **MCP nedir? Neden tool'ları direkt fonksiyon olarak çağırmadınız?**
   MCP, araçları LLM uygulamalarına standart bir protokolle sunmanın yolu. Ajan kodu `kitchen_logic`'i hiç import etmiyor. Tool'lar ayrı bir process'te (server) çalışıyor, iletişim stdio üzerinden JSON-RPC ile oluyor. PDF bunu zorunlu tutuyor.
2. **Tool discovery nasıl çalışıyor?** Açılışta client `list_tools()` gönderiyor. Server her tool'un adını, açıklamasını ve parametre şemasını dönüyor. Bu liste LLM'e veriliyor. Ajan kodunda hiçbir tool adı sabit yazılı değil (`DISABLED_TOOLS` demosu bunu kanıtlıyor).
3. **Ajan sabit bir sırayla mı çalışıyor?** Hayır. Her adımda LLM, isteğe ve önceki tool sonuçlarına bakarak bir sonraki tool'u seçiyor. Senaryo 4'te sonuca göre farklı tarife geçiyor.
4. **Görevin bittiğine kim karar veriyor?** LLM tool çağırmayı bırakıp kullanıcıya cevap yazınca görev tamamlanmış sayılıyor (`status=completed`). Ayrıca güvenlik için adım limiti var (`MAX_STEPS`).
5. **Tool hata verirse ne oluyor?** Server hatayı `is_error=true` olarak dönüyor. Ajan çökmüyor, hata mesajını LLM'e geri veriyor. LLM argümanı düzeltip tekrar deniyor ya da kullanıcıya açıklıyor. Aynı hatalı çağrı ikinci kez çalıştırılmıyor.
6. **LLM olmayan bir tool uydurursa?** Ajan çağrıyı çalıştırmıyor, "Unknown tool, mevcut tool'lar şunlar" mesajını LLM'e geri veriyor.
7. **Sonsuz döngüye girerse?** `MAX_STEPS` dolunca ajan tool'ları kapatıp eldeki bilgiyle son bir cevap istiyor (`status=step_limit`).
8. **Planlama nerede yapılıyor?** Döngüden önce ayrı bir planlama çağrısı var. LLM keşfedilen tool kataloğunu görüp kısa bir plan yazıyor. Plan ekranda gösteriliyor ve döngüye "sonuçlara göre uyarla" notuyla veriliyor.
9. **Durum (state) nerede tutuluyor?** `AgentRun` nesnesinde: plan, adım sayısı, her tool çağrısı (argüman, sonuç, süre, başarı), plan değişiklikleri, final cevap. Her çalıştırma `logs/` altına JSON olarak kaydediliyor.
10. **Neden LangChain kullanmadınız?** PDF "custom agent architecture" kullanılmasına izin veriyor. Döngüyü kendimiz yazdık ki her satırı açıklayabilelim. Kara kutu yok.
11. **Kullanıcı Türkçe yazıyor ama veri İngilizce, nasıl oluyor?** LLM isteği anlıyor, tool argümanlarını İngilizceye çevirerek gönderiyor (ör. "süt" → "milk"), cevabı Türkçe veriyor. Bu da projenin NLP tarafı.
12. **"Sonuç yok" ile "hata" arasındaki fark ne?** Geçersiz girdi hatadır (`is_error`). Filtreye uyan tarif olmaması ise normal bir sonuçtur (`result_count: 0`). Ajanın bu duruma karar vermesi gerekir: filtreyi gevşetir ya da açıklar (Senaryo 5).
