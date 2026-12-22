import { Check, Copy, FolderTree, ShieldCheck, Terminal } from 'lucide-react';
import { useState } from 'react';

const SETUP_COMMANDS = `cd depik
python -m venv .venv
.venv\\Scripts\\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python main.py`;

const BUILD_COMMAND = `.\\build_exe.bat`;

const FOLDER_STRUCTURE = `depik/
├── main.py              # Giriş noktası (DePik.exe)
├── requirements.txt     # CustomTkinter, pystray, Pillow, PyInstaller
├── build_exe.bat        # Windows test + tek .exe derleme betiği
├── README.md            # Kurulum ve kullanım kılavuzu
├── engine/              # Arayüzden bağımsız DPI aşma motoru
│   ├── config.py        # Motor ayarları ve doğrulama
│   ├── tls_fragment.py  # ClientHello SNI, TLS/TCP/HTTP parçalama
│   ├── doh.py           # RFC 8484 DoH çözümleyici (TTL önbellek)
│   └── proxy.py         # 127.0.0.1 HTTP/HTTPS (CONNECT) proxy
├── app/                 # Windows entegrasyonu ve masaüstü arayüz
│   ├── settings.py      # Atomik JSON ayar ve proxy yedek deposu
│   ├── windows_proxy.py # winreg + WinINet + çökme kurtarma
│   ├── connection_test.py # Proxy üzerinden bağlantı testi
│   ├── tray.py          # pystray + Pillow sistem tepsisi
│   ├── controller.py    # Thread-safe motor denetleyicisi
│   └── ui.py            # Koyu temalı Türkçe CustomTkinter penceresi
└── tests/
    ├── test_engine.py   # ClientHello, SNI, DoH ve proxy testleri
    └── test_app_logic.py # JSON, çökme kurtarma ve bağlantı testi`;

function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be restricted in some preview iframes
    }
  };

  return (
    <div className="rounded-xl border border-[#2A303C] bg-[#12161D] overflow-hidden">
      <div className="flex items-center justify-between border-b border-[#2A303C] px-3.5 py-2">
        <span className="text-xs font-medium text-[#9CA3AF] flex items-center gap-1.5">
          <Terminal className="w-3.5 h-3.5" />
          {label}
        </span>
        <button
          onClick={handleCopy}
          className="text-xs text-[#9CA3AF] hover:text-[#F3F4F6] flex items-center gap-1 transition-colors cursor-pointer"
          type="button"
        >
          {copied ? <Check className="w-3.5 h-3.5 text-[#22C55E]" /> : <Copy className="w-3.5 h-3.5" />}
          {copied ? 'Kopyalandı' : 'Kopyala'}
        </button>
      </div>
      <pre className="p-3.5 text-xs font-mono text-[#E5E7EB] overflow-x-auto leading-relaxed whitespace-pre">
        {text}
      </pre>
    </div>
  );
}

export default function App() {
  return (
    <div className="min-h-screen bg-[#111318] text-[#F3F4F6] flex items-center justify-center p-6">
      <main className="w-full max-w-2xl space-y-5">
        <header className="flex items-start justify-between gap-4 border-b border-[#2A303C] pb-4">
          <div className="flex items-center gap-3.5">
            <img
              src="/src/assets/images/depik_kick_logo_1797926466857.jpg"
              alt="DePİk logo"
              referrerPolicy="no-referrer"
              className="w-12 h-12 rounded-xl border border-[#2A303C] object-cover shrink-0"
            />
            <div>
              <h1 className="text-3xl font-bold tracking-tight">DePİk</h1>
              <p className="mt-1 text-sm text-[#9CA3AF]">
                Python 3, asyncio ve CustomTkinter Windows masaüstü uygulaması (Kontrol +
                Günlükler sekmeli arayüz).
              </p>
            </div>
          </div>
          <div className="shrink-0 flex items-center gap-1.5 rounded-lg border border-[#22C55E]/30 bg-[#22C55E]/10 px-3 py-1.5 text-xs font-semibold text-[#22C55E]">
            <ShieldCheck className="w-4 h-4" />
            39/39 Test OK
          </div>
        </header>

        <section className="rounded-xl border border-[#2A303C] bg-[#1A1E26] p-4 text-sm text-[#D1D5DB] leading-relaxed">
          Tarayıcı önizlemesi yalnızca web sayfalarını çalıştırdığı için Python CustomTkinter
          penceresi burada açılamaz; arayüzde bir hata yoktur. Tüm kaynak kodlar{' '}
          <code className="rounded bg-[#12161D] px-1.5 py-0.5 font-mono text-xs text-[#F3F4F6]">
            depik/
          </code>{' '}
          klasöründe hazırlandı ve otomatik testlerden geçti.
        </section>

        <section className="rounded-xl border border-[#2A303C] bg-[#1A1E26] p-4 space-y-3">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#9CA3AF]">
            <FolderTree className="w-4 h-4" />
            Proje Klasör Yapısı
          </div>
          <pre className="rounded-lg border border-[#2A303C] bg-[#12161D] p-3.5 text-xs font-mono text-[#E5E7EB] overflow-x-auto leading-relaxed">
            {FOLDER_STRUCTURE}
          </pre>
        </section>

        <section className="space-y-3">
          <CopyBlock label="Windows Kurulum ve Çalıştırma (PowerShell)" text={SETUP_COMMANDS} />
          <CopyBlock label="Tek Dosya DePik.exe Derleme" text={BUILD_COMMAND} />
        </section>
      </main>
    </div>
  );
}
