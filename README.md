# Saklaz Short Studio

Uzun videolarından otomatik dikey short (YouTube Shorts, Reels, TikTok) çıkaran program.
Bilgisayarında çalışır, telefondan aynı Wi-Fi üzerinden kullanılır. İnternete video göndermez, ücretsizdir.

## Ne yapar
- Videoyu inceler: bulanık, sarsıntılı kayan kısımları atar, en net çekimleri seçer.
- Konuşmalı videoda en iyi bölümleri bulur, sessizlikleri keser, kelime kelime animasyonlu altyazı ekler.
- Konuşmasız videoda müzik klibi temposunda kurgu yapar: titreme giderme, hızlandırma, zoom geçişleri, "whoosh" sesleri.
- Başlık kartı, sahne etiketleri, ilerleme çubuğu, renk ayarı ve sosyal medya ses seviyesi ekler.
- 1080x1920, 30 kare/sn MP4 verir.

## Kurulum (Windows)
1. `SaklazShortStudio-Kurulum.exe` dosyasını aç ve kur.
2. Masaüstündeki **Saklaz Short Studio** kısayoluna tıkla. Siyah bir pencere açılır, tarayıcı da kendiliğinden açılır.
3. Windows "ağ erişimine izin ver" diye sorarsa **Özel ağlar** için izin ver. Telefonun bağlanabilmesi için bu gerekli.
4. Program açıkken siyah pencereyi kapatma; kapatınca program durur.

## Telefondan kullanım
1. Telefon, bilgisayarla aynı Wi-Fi'ye bağlı olsun.
2. Bilgisayardaki sayfada görünen QR kodu telefon kamerasıyla okut.
3. Açılan sayfada tarayıcı menüsünden **Ana ekrana ekle** dersen uygulama gibi simge olur.
4. Videoyu seç, ayarları yap, **Short'ları çıkar**. Bitince izle, beğenmediğin başlığı düzelt, **İndir**.

## Claude ile daha akıllı seçim (isteğe bağlı, ek ücret yok)
Bilgisayarında Claude Code kurulu ve hesabına giriş yapılmışsa program bunu kendisi bulur.
Başlıkları, sahne etiketlerini ve konuşmalı videoda en iyi bölümleri Claude'a seçtirir.
Bu, senin mevcut Claude aboneliğini kullanır; API anahtarı ya da ayrı ödeme gerekmez.
Kurulu değilse program kendi yöntemiyle çalışmaya devam eder.

## Altyazı
Konuşmalı videolarda altyazı için ilk kullanımda konuşma tanıma modeli (yaklaşık 500 MB) bir kez indirilir,
sonra internetsiz çalışır. Ekran kartı (NVIDIA) varsa otomatik olarak daha hızlı çalışır.

## Kaynaktan çalıştırma (geliştirici)
```
pip install -r requirements.txt
python run.py
```
FFmpeg'in PATH üzerinde olması gerekir (titreme giderme için vid.stab içeren tam sürüm önerilir).
İşler `%USERPROFILE%\.saklaz-short\jobs` klasöründe saklanır.

## Klasörler
- `shortstudio/analysis.py`: netlik, hareket, sahne değişimi, yüz, ses seviyesi incelemesi
- `shortstudio/transcribe.py`: konuşmayı kelime zamanlı yazıya döker (faster-whisper)
- `shortstudio/planner.py`: hangi bölümlerin, hangi hızda kullanılacağını seçer
- `shortstudio/render.py`: kare kare kurgu, animasyonlar, altyazı, ses miksajı
- `shortstudio/styles.py`: Sanayi, Viral, Temiz stilleri
- `shortstudio/server.py` ve `shortstudio/web/`: telefon ve bilgisayar arayüzü
- `packaging/`: Windows kurulum dosyası tarifi (GitHub Actions ile derlenir)

Yazı tipleri (Montserrat, Anton, Poppins) SIL Open Font License ile dağıtılır.
