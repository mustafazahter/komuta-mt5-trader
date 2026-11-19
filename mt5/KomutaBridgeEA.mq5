//+------------------------------------------------------------------+
//|                                               KomutaBridgeEA.mq5 |
//|  mt5-trader çekirdeğinin komutlarını MT5'te uygulayan EA.        |
//|  Sözleşme: docs/EA-PROTOKOLU.md (protokol v1, POST /ea/sync)     |
//|                                                                  |
//|  tradegram'ın TradegramEA.mq5'inden sadeleştirildi: aktarım       |
//|  (WebRequest + WinINet yedeği), eşzamanlama döngüsü, emir         |
//|  yürütme ve olay raporlaması korundu; konsensüs, TP kademesi ve   |
//|  EA içi stop yönetimi çıkarıldı.                                  |
//|                                                                  |
//|  DİKKAT: Bu dosya geliştirme makinesinde DERLENMEDİ (MetaEditor   |
//|  yok). İlk kurulumda konteyner logundaki "metaeditor:" satırlarını |
//|  kontrol et ("Result: 0 errors" görmelisin).                      |
//+------------------------------------------------------------------+
#property copyright "komuta-stack mt5-trader (MIT)"
#property version   "1.00"
#property description "mt5-trader core <-> MT5 bridge (POST /ea/sync)"

#include <Trade\Trade.mqh>

//--- Windows HTTP (WinINet). WebRequest izin listesi yalnız terminal penceresinden verilebildiği için
//--- çekirdeğe (yerel adres) bu yolla da bağlanılır; "DLL kullanımına izin" gerekir.
#import "wininet.dll"
long InternetOpenW(string agent, int accessType, string proxy, string bypass, int flags);
long InternetConnectW(long hInternet, string server, int port, string user, string pass, int service, int flags, long context);
long HttpOpenRequestW(long hConnect, string verb, string object, string version, string referrer, long acceptTypes, int flags, long context);
int  HttpSendRequestW(long hRequest, string headers, int headersLen, uchar &data[], int dataLen);
int  HttpQueryInfoW(long hRequest, int infoLevel, int &value, int &valueLen, int &index);
int  InternetReadFile(long hFile, uchar &buffer[], int toRead, int &read);
int  InternetSetOptionW(long hInternet, int option, int &value, int valueLen);
int  InternetCloseHandle(long hInternet);
#import

//+------------------------------------------------------------------+
//| Girdiler                                                         |
//+------------------------------------------------------------------+
input string CoreUrl        = "http://127.0.0.1:8080/ea/sync"; // Core sync URL (tek konteyner: yerel adres)
input string EaToken        = "";      // X-EA-Token; boş = MQL5\Files\komuta_ea_token.txt (konteyner yazar)
input long   MagicNumber    = 770088;  // Magic number (çekirdek EA_MAGIC ile aynı)
input int    SyncIntervalMs = 1000;    // Sync interval (ms)
input int    HttpTimeoutMs  = 2000;    // HTTP timeout (ms)
input int    HttpMode       = 0;       // 0=otomatik (WebRequest, izin yoksa WinINet), 1=yalnız WebRequest, 2=yalnız WinINet

//+------------------------------------------------------------------+
//| Sabitler                                                         |
//+------------------------------------------------------------------+
#define EA_VERSION            "1.00"
#define PROTOCOL_VERSION      1
#define TOKEN_FILE            "komuta_ea_token.txt"
#define MAX_CMD_HISTORY       200      // tekrar uygulamayı önlemek için saklanan cmd_id sayısı
#define MAX_EVENTS            1000     // kuyruk üst sınırı (core uzun süre kapalıysa)
#define MAX_EVENTS_PER_SYNC   200      // tek istekte gönderilen olay sayısı
#define MAX_COMMANDS          50       // tek yanıtta kabul edilen komut sayısı
#define MAX_WATCH             30       // fiyatı raporlanan en fazla sembol
#define MARGIN_SHARE          0.5      // OrderCalcMargin serbest marjın en fazla %50'si
#define CLOSE_DEVIATION_PTS   1000     // kapatma emirlerinde izin verilen sapma (point)
#define DEFAULT_DEVIATION_PTS 200      // komutta max_deviation yoksa
#define EXPIRY_SKEW_SEC       5        // expires_at için saat farkı payı
#define LOG_THROTTLE_MS       60000    // tekrarlayan hata logları arası en az süre
#define MAX_PENDING_DEALS     200
#define MAX_DEAL_ATTEMPTS     20
#define MAX_KNOWN_TICKETS     500
#define MAX_OPEN_DEVIATION_PTS 200     // OPEN max_deviation üst sınırı (point); çekirdek MAX_DEVIATION_POINTS <= 200
#define MAX_BOT_CHARTS        8        // aynı anda en çok bot grafiği (ATTACH_EA)
#define LOCK_OWNER_WAIT_MS    50       // kilit bayrağı 1 ama sahip henüz yazılmamış: bekleme adımı
#define LOCK_OWNER_WAIT_STEPS 10       // en çok 10 x 50 ms

#define CMD_FAILED            0
#define CMD_OK                1
#define CMD_PENDING           2        // uygulama başladı ama sonuç yazılamadı (EA çöktü vb.)

#define RETCODE_POSITION_CLOSED 10036  // TRADE_RETCODE_POSITION_CLOSED
#define RETCODE_INVALID_FILL    10030  // TRADE_RETCODE_INVALID_FILL

//--- JSON düğüm tipleri
#define JT_NULL               0
#define JT_BOOL               1
#define JT_NUM                2
#define JT_STR                3
#define JT_ARR                4
#define JT_OBJ                5

#define JSON_MAX_LEN          262144
#define JSON_MAX_NODES        4096
#define JSON_MAX_DEPTH        16

//+------------------------------------------------------------------+
//| Küçük JSON ayrıştırıcı                                           |
//| Düğümler tek dizide tutulur; çocuklar first/next ile bağlanır.   |
//+------------------------------------------------------------------+
struct JsonNode
  {
   int               type;
   string            key;
   string            text;     // string değeri ya da sayının ham metni
   double            num;
   bool              flag;
   int               first;
   int               last;
   int               next;
   int               count;
  };

class CJsonDoc
  {
private:
   JsonNode          m_nodes[];
   int               m_count;
   string            m_src;
   int               m_len;
   int               m_pos;
   string            m_error;

   ushort            Peek(void) const { return (m_pos < m_len) ? StringGetCharacter(m_src, m_pos) : (ushort)0; }
   void              SkipWs(void);
   bool              Fail(const string msg);
   int               AddNode(const int type, const string key, const int parent);
   bool              ParseValue(const int parent, const string key, const int depth);
   bool              ParseString(string &out);
   bool              ParseNumber(const int parent, const string key);
   bool              ParseLiteral(const string word);
   int               ReadDigits(void);
public:
                     CJsonDoc(void) : m_count(0), m_len(0), m_pos(0) {}
   bool              Parse(const string text);
   string            Error(void) const { return m_error; }
   int               Type(const int n) const { return (n >= 0 && n < m_count) ? m_nodes[n].type : -1; }
   int               Size(const int n) const { return (n >= 0 && n < m_count) ? m_nodes[n].count : 0; }
   int               Find(const int obj, const string key) const;
   int               At(const int arr, const int idx) const;
   bool              NodeNumber(const int n, double &val) const;
   bool              NodeLong(const int n, long &val) const;
   bool              GetNumber(const int obj, const string key, double &val) const;
   bool              GetLong(const int obj, const string key, long &val) const;
   bool              GetString(const int obj, const string key, string &val) const;
   bool              GetBool(const int obj, const string key, bool &val) const;
   bool              NodeString(const int n, string &val) const;
  };

//--- güvenli alt dize (uzunluk 0 ise boş döner)
string SubStr(const string s, const int start, const int len)
  {
   if(len <= 0 || start < 0 || start >= StringLen(s))
      return "";
   return StringSubstr(s, start, len);
  }

bool CJsonDoc::Fail(const string msg)
  {
   if(m_error == "")
      m_error = msg + " at offset " + IntegerToString(m_pos);
   return false;
  }

void CJsonDoc::SkipWs(void)
  {
   while(m_pos < m_len)
     {
      ushort c = StringGetCharacter(m_src, m_pos);
      if(c != ' ' && c != '\t' && c != '\n' && c != '\r')
         break;
      m_pos++;
     }
  }

int CJsonDoc::AddNode(const int type, const string key, const int parent)
  {
   if(m_count >= JSON_MAX_NODES)
     {
      Fail("too many nodes");
      return -1;
     }
   if(ArrayResize(m_nodes, m_count + 1, 128) < 0)
     {
      Fail("out of memory");
      return -1;
     }
   int i = m_count;
   m_nodes[i].type  = type;
   m_nodes[i].key   = key;
   m_nodes[i].text  = "";
   m_nodes[i].num   = 0.0;
   m_nodes[i].flag  = false;
   m_nodes[i].first = -1;
   m_nodes[i].last  = -1;
   m_nodes[i].next  = -1;
   m_nodes[i].count = 0;
   m_count++;
   if(parent >= 0)
     {
      if(m_nodes[parent].first < 0)
         m_nodes[parent].first = i;
      else
         m_nodes[m_nodes[parent].last].next = i;
      m_nodes[parent].last = i;
      m_nodes[parent].count++;
     }
   return i;
  }

bool CJsonDoc::Parse(const string text)
  {
   ArrayResize(m_nodes, 0);
   m_count = 0;
   m_src   = text;
   m_len   = StringLen(text);
   m_pos   = 0;
   m_error = "";
   if(m_len == 0)
      return Fail("empty body");
   if(m_len > JSON_MAX_LEN)
      return Fail("body too large");
//--- BOM varsa atla
   if(StringGetCharacter(m_src, 0) == 0xFEFF)
      m_pos = 1;
   if(!ParseValue(-1, "", 0))
      return false;
   SkipWs();
   if(m_pos < m_len)
      return Fail("trailing characters");
   return true;
  }

bool CJsonDoc::ParseValue(const int parent, const string key, const int depth)
  {
   if(depth > JSON_MAX_DEPTH)
      return Fail("nesting too deep");
   SkipWs();
   if(m_pos >= m_len)
      return Fail("unexpected end of input");
   ushort c = Peek();
//--- nesne
   if(c == '{')
     {
      int obj = AddNode(JT_OBJ, key, parent);
      if(obj < 0)
         return false;
      m_pos++;
      SkipWs();
      if(Peek() == '}')
        {
         m_pos++;
         return true;
        }
      while(m_pos < m_len)
        {
         SkipWs();
         if(Peek() != '"')
            return Fail("expected object key");
         string k = "";
         if(!ParseString(k))
            return false;
         SkipWs();
         if(Peek() != ':')
            return Fail("expected ':'");
         m_pos++;
         if(!ParseValue(obj, k, depth + 1))
            return false;
         SkipWs();
         ushort d = Peek();
         if(d == ',')
           {
            m_pos++;
            continue;
           }
         if(d == '}')
           {
            m_pos++;
            return true;
           }
         return Fail("expected ',' or '}'");
        }
      return Fail("unterminated object");
     }
//--- dizi
   if(c == '[')
     {
      int arr = AddNode(JT_ARR, key, parent);
      if(arr < 0)
         return false;
      m_pos++;
      SkipWs();
      if(Peek() == ']')
        {
         m_pos++;
         return true;
        }
      while(m_pos < m_len)
        {
         if(!ParseValue(arr, "", depth + 1))
            return false;
         SkipWs();
         ushort d = Peek();
         if(d == ',')
           {
            m_pos++;
            continue;
           }
         if(d == ']')
           {
            m_pos++;
            return true;
           }
         return Fail("expected ',' or ']'");
        }
      return Fail("unterminated array");
     }
//--- metin
   if(c == '"')
     {
      string s = "";
      if(!ParseString(s))
         return false;
      int sn = AddNode(JT_STR, key, parent);
      if(sn < 0)
         return false;
      m_nodes[sn].text = s;
      return true;
     }
//--- sayı
   if(c == '-' || (c >= '0' && c <= '9'))
      return ParseNumber(parent, key);
//--- sabitler
   if(c == 't' || c == 'f')
     {
      bool val = (c == 't');
      if(!ParseLiteral(val ? "true" : "false"))
         return false;
      int bn = AddNode(JT_BOOL, key, parent);
      if(bn < 0)
         return false;
      m_nodes[bn].flag = val;
      return true;
     }
   if(c == 'n')
     {
      if(!ParseLiteral("null"))
         return false;
      return (AddNode(JT_NULL, key, parent) >= 0);
     }
   return Fail("unexpected character");
  }

bool CJsonDoc::ParseLiteral(const string word)
  {
   int n = StringLen(word);
   if(SubStr(m_src, m_pos, n) != word)
      return Fail("invalid literal");
   m_pos += n;
   return true;
  }

int CJsonDoc::ReadDigits(void)
  {
   int n = 0;
   while(m_pos < m_len)
     {
      ushort c = StringGetCharacter(m_src, m_pos);
      if(c < '0' || c > '9')
         break;
      m_pos++;
      n++;
     }
   return n;
  }

bool CJsonDoc::ParseNumber(const int parent, const string key)
  {
   int start = m_pos;
   if(Peek() == '-')
      m_pos++;
   if(ReadDigits() == 0)
      return Fail("invalid number");
   if(Peek() == '.')
     {
      m_pos++;
      if(ReadDigits() == 0)
         return Fail("invalid number");
     }
   int mantissaEnd = m_pos;
   int exponent = 0;
   ushort e = Peek();
   if(e == 'e' || e == 'E')
     {
      m_pos++;
      int sign = 1;
      ushort s = Peek();
      if(s == '+' || s == '-')
        {
         if(s == '-')
            sign = -1;
         m_pos++;
        }
      int expStart = m_pos;
      int expDigits = ReadDigits();
      if(expDigits == 0 || expDigits > 3)
         return Fail("invalid number exponent");
      exponent = sign * (int)StringToInteger(SubStr(m_src, expStart, expDigits));
     }
   string raw = SubStr(m_src, start, m_pos - start);
   double val = StringToDouble(SubStr(m_src, start, mantissaEnd - start));
   if(exponent != 0)
      val = val * MathPow(10.0, exponent);
   if(!MathIsValidNumber(val))
      return Fail("invalid number value");
   int nn = AddNode(JT_NUM, key, parent);
   if(nn < 0)
      return false;
   m_nodes[nn].text = raw;
   m_nodes[nn].num  = val;
   return true;
  }

bool CJsonDoc::ParseString(string &out)
  {
   out = "";
   if(Peek() != '"')
      return Fail("expected string");
   m_pos++;
   int start = m_pos;
   while(m_pos < m_len)
     {
      ushort c = StringGetCharacter(m_src, m_pos);
      if(c == '"')
        {
         out += SubStr(m_src, start, m_pos - start);
         m_pos++;
         return true;
        }
      if(c == '\\')
        {
         out += SubStr(m_src, start, m_pos - start);
         m_pos++;
         if(m_pos >= m_len)
            return Fail("invalid escape");
         ushort esc = StringGetCharacter(m_src, m_pos);
         if(esc == '"')
            out += "\"";
         else
            if(esc == '\\')
               out += "\\";
            else
               if(esc == '/')
                  out += "/";
               else
                  if(esc == 'b')
                     out += ShortToString(8);
                  else
                     if(esc == 'f')
                        out += ShortToString(12);
                     else
                        if(esc == 'n')
                           out += "\n";
                        else
                           if(esc == 'r')
                              out += "\r";
                           else
                              if(esc == 't')
                                 out += "\t";
                              else
                                 if(esc == 'u')
                                   {
                                    if(m_pos + 4 >= m_len)
                                       return Fail("invalid \\u escape");
                                    int code = 0;
                                    for(int k = 1; k <= 4; k++)
                                      {
                                       ushort h = StringGetCharacter(m_src, m_pos + k);
                                       int v = -1;
                                       if(h >= '0' && h <= '9')
                                          v = h - '0';
                                       else
                                          if(h >= 'a' && h <= 'f')
                                             v = h - 'a' + 10;
                                          else
                                             if(h >= 'A' && h <= 'F')
                                                v = h - 'A' + 10;
                                       if(v < 0)
                                          return Fail("invalid \\u escape");
                                       code = code * 16 + v;
                                      }
                                    if(code > 0)
                                       out += ShortToString((ushort)code);
                                    m_pos += 4;
                                   }
                                 else
                                    return Fail("invalid escape");
         m_pos++;
         start = m_pos;
         continue;
        }
      if(c < 0x20)
         return Fail("control character in string");
      m_pos++;
     }
   return Fail("unterminated string");
  }

int CJsonDoc::Find(const int obj, const string key) const
  {
   if(Type(obj) != JT_OBJ)
      return -1;
   for(int c = m_nodes[obj].first; c >= 0; c = m_nodes[c].next)
      if(m_nodes[c].key == key)
         return c;
   return -1;
  }

int CJsonDoc::At(const int arr, const int idx) const
  {
   if(Type(arr) != JT_ARR || idx < 0)
      return -1;
   int i = 0;
   for(int c = m_nodes[arr].first; c >= 0; c = m_nodes[c].next)
     {
      if(i == idx)
         return c;
      i++;
     }
   return -1;
  }

bool CJsonDoc::NodeNumber(const int n, double &val) const
  {
   if(Type(n) != JT_NUM)
      return false;
   val = m_nodes[n].num;
   return true;
  }

bool CJsonDoc::NodeLong(const int n, long &val) const
  {
   if(Type(n) != JT_NUM)
      return false;
   string raw = m_nodes[n].text;
   if(StringFind(raw, ".") < 0 && StringFind(raw, "e") < 0 && StringFind(raw, "E") < 0)
     {
      if(StringLen(raw) > 18)
         return false;
      val = StringToInteger(raw);
      return true;
     }
//--- 42.0 gibi tam sayı değerli ondalıklar da kabul edilir
   double d = m_nodes[n].num;
   if(MathAbs(d) > 9.0e15 || MathAbs(d - MathRound(d)) > 1e-9)
      return false;
   val = (long)MathRound(d);
   return true;
  }

bool CJsonDoc::GetNumber(const int obj, const string key, double &val) const
  {
   return NodeNumber(Find(obj, key), val);
  }

bool CJsonDoc::GetLong(const int obj, const string key, long &val) const
  {
   return NodeLong(Find(obj, key), val);
  }

bool CJsonDoc::GetString(const int obj, const string key, string &val) const
  {
   int n = Find(obj, key);
   if(Type(n) != JT_STR)
      return false;
   val = m_nodes[n].text;
   return true;
  }

bool CJsonDoc::GetBool(const int obj, const string key, bool &val) const
  {
   int n = Find(obj, key);
   if(Type(n) != JT_BOOL)
      return false;
   val = m_nodes[n].flag;
   return true;
  }

bool CJsonDoc::NodeString(const int n, string &val) const
  {
   if(Type(n) != JT_STR)
      return false;
   val = m_nodes[n].text;
   return true;
  }

//+------------------------------------------------------------------+
//| JSON üretme yardımcıları                                         |
//| ASCII dışındaki her karakter \uXXXX olarak yazılır; böylece      |
//| gövde ve kuyruk dosyası her zaman saf ASCII olur.                |
//+------------------------------------------------------------------+
string JsonEscape(const string s)
  {
   string out = "";
   int n = StringLen(s);
   for(int i = 0; i < n; i++)
     {
      ushort c = StringGetCharacter(s, i);
      if(c == '"')
         out += "\\\"";
      else
         if(c == '\\')
            out += "\\\\";
         else
            if(c == '\n')
               out += "\\n";
            else
               if(c == '\r')
                  out += "\\r";
               else
                  if(c == '\t')
                     out += "\\t";
                  else
                     if(c < 0x20 || c > 0x7E)
                        out += StringFormat("\\u%04X", (int)c);
                     else
                        out += ShortToString(c);
     }
   return out;
  }

string JsonStr(const string s)                 { return "\"" + JsonEscape(s) + "\""; }
string JsonBool(const bool b)                  { return b ? "true" : "false"; }
string JsonInt(const long v)                   { return IntegerToString(v); }
string JsonNum(const double v, const int digits)
  {
   if(!MathIsValidNumber(v))
      return "0";
   return DoubleToString(v, digits);
  }

//+------------------------------------------------------------------+
//| Durum                                                            |
//+------------------------------------------------------------------+
struct PendingDeal
  {
   ulong             deal;
   int               attempts;
  };

CTrade      g_trade;
string      g_token       = "";
int         g_syncMs      = 1000;
int         g_httpTimeout = 5000;
bool        g_useWinInet  = false;     // WebRequest izni yoksa WinINet'e geçildi
long        g_hInet       = 0;         // WinINet oturumu (açılışta bir kez)
bool        g_isTester    = false;

//--- çekirdeğin son yanıtından: mod ve izlenecek semboller
string      g_mode        = "";        // demo | dry | live | locked ("" = henüz yanıt yok)
bool        g_liveAck     = false;
string      g_watch[];
int         g_watchCount  = 0;
long        g_botMagics[];             // barındırılan bot / strateji magic'leri (çekirdeğin bot_magics listesi)
int         g_botMagicCount = 0;

//--- gönderilmeyi bekleyen olaylar (her biri tek satır JSON nesnesi)
string      g_events[];
int         g_eventCount  = 0;
long        g_eventsDropped = 0;       // kuyruk dolunca düşen olay sayısı; sonraki senkronda events_dropped ile bildirilir

//--- bot politikası: son görülen hesap anahtarı (login|server|trade_mode); değişirse bot grafikleri kapatılır
string      g_acctKey     = "";

//--- uygulanmış komutlar (tekrar uygulamayı önler)
long        g_cmdIds[];
int         g_cmdStatus[];
int         g_cmdCount    = 0;

//--- bizim olduğu bilinen pozisyon biletleri (kapanış olayları için)
ulong       g_known[];
int         g_knownCount  = 0;

//--- OnTradeTransaction'da henüz okunamayan anlaşmalar
PendingDeal g_pending[];
int         g_pendingCount = 0;

//--- dosya adları
string      g_cmdFile     = "";
string      g_eventFile   = "";

//--- log kısma
int         g_httpFailStreak  = 0;
ulong       g_lastHttpLogMs   = 0;
string      g_lastMode        = "";

//+------------------------------------------------------------------+
//| Genel yardımcılar (sembol parametreli)                           |
//+------------------------------------------------------------------+
int SymDigits(const string sym)
  {
   return (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
  }

double SymPoint(const string sym)
  {
   double p = SymbolInfoDouble(sym, SYMBOL_POINT);
   return (p > 0.0) ? p : 0.00001;
  }

string PxS(const string sym, const double p)
  {
   return DoubleToString(p, SymDigits(sym));
  }

int VolumeDigits(const double step)
  {
   int d = 0;
   double s = step;
   while(d < 8 && MathAbs(s - MathRound(s)) > 1e-8)
     {
      s *= 10.0;
      d++;
     }
   return d;
  }

int VolDigitsS(const string sym)
  {
   double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
   return (step > 0.0) ? VolumeDigits(step) : 2;
  }

bool IsHedging()
  {
   return (AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING);
  }

//--- fiyatı tick boyutuna ve basamağa yuvarla
double NormPriceS(const string sym, const double p)
  {
   int digits = SymDigits(sym);
   double ts = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
   if(ts > 0.0)
      return NormalizeDouble(MathRound(p / ts) * ts, digits);
   return NormalizeDouble(p, digits);
  }

//--- hacmi adıma aşağı yuvarla (risk asla artmaz)
double NormalizeVolumeDownS(const string sym, const double v)
  {
   double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
   if(step <= 0.0 || v <= 0.0)
      return 0.0;
   double n = MathFloor(v / step + 1e-7) * step;
   return NormalizeDouble(n, VolumeDigits(step));
  }

ulong DeviationPointsS(const string sym, const double priceDistance)
  {
   double pt = SymPoint(sym);
   if(priceDistance <= 0.0)
      return DEFAULT_DEVIATION_PTS;
   return (ulong)MathMin(MathRound(priceDistance / pt), 1000000.0);
  }

//--- sunucu zamanını UTC Unix saniyesine çevir (fark 30 dk'ya yuvarlanır)
long ServerToUtc(const datetime t)
  {
   if(t == 0)
      return 0;
   long off = (long)TimeTradeServer() - (long)TimeGMT();
   off = (long)MathRound((double)off / 1800.0) * 1800;
   return (long)t - off;
  }

bool IsRequote(const uint rc)
  {
   return (rc == TRADE_RETCODE_REQUOTE || rc == TRADE_RETCODE_PRICE_CHANGED || rc == TRADE_RETCODE_PRICE_OFF);
  }

bool IsDealSuccess(const uint rc)
  {
   return (rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED);
  }

//--- gönderilecek piyasa emri için desteklenen doldurma tipi
ENUM_ORDER_TYPE_FILLING PickFillingS(const string sym)
  {
   long modes = SymbolInfoInteger(sym, SYMBOL_FILLING_MODE);
   if((modes & SYMBOL_FILLING_FOK) != 0)
      return ORDER_FILLING_FOK;
   if((modes & SYMBOL_FILLING_IOC) != 0)
      return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
  }

//--- algoritmik işlem izni (terminal, EA, hesap)
bool TradeAllowed(string &why)
  {
   why = "";
   if(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) == 0)
     {
      why = "10027 autotrading disabled: 'Algo Trading' is off in the terminal";
      return false;
     }
   if(MQLInfoInteger(MQL_TRADE_ALLOWED) == 0)
     {
      why = "10027 autotrading disabled: 'Allow Algo Trading' is off in the EA properties";
      return false;
     }
   if(AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) == 0)
     {
      why = "trading is not allowed on this account (investor password login?)";
      return false;
     }
   if(AccountInfoInteger(ACCOUNT_TRADE_EXPERT) == 0)
     {
      why = "10026 automated trading is disabled by the broker for this account";
      return false;
     }
   return true;
  }

string AccountTradeModeName()
  {
   long m = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(m == ACCOUNT_TRADE_MODE_DEMO)
      return "demo";
   if(m == ACCOUNT_TRADE_MODE_CONTEST)
      return "contest";
   if(m == ACCOUNT_TRADE_MODE_REAL)
      return "real";
   return "unknown";
  }

//--- MOD KORUMASI: demo modunda yalnız DEMO hesap, live modunda yalnız live_ack ile; başka her mod reddedilir
bool ModeAllows(string &why)
  {
   why = "";
   if(g_mode == "demo")
     {
      if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
        {
         why = "MODE=demo but this account is not a DEMO account (" + AccountTradeModeName() + "); refused";
         return false;
        }
      return true;
     }
   if(g_mode == "live")
     {
      if(!g_liveAck)
        {
         why = "MODE=live without LIVE_ACK; refused";
         return false;
        }
      return true;
     }
   why = "mode '" + g_mode + "' does not allow trading; refused";
   return false;
  }

string TradeModeName(const long mode)
  {
   if(mode == SYMBOL_TRADE_MODE_DISABLED)
      return "disabled";
   if(mode == SYMBOL_TRADE_MODE_LONGONLY)
      return "longonly";
   if(mode == SYMBOL_TRADE_MODE_SHORTONLY)
      return "shortonly";
   if(mode == SYMBOL_TRADE_MODE_CLOSEONLY)
      return "closeonly";
   if(mode == SYMBOL_TRADE_MODE_FULL)
      return "full";
   return "unknown";
  }

bool SymbolAllowsOpen(const string sym, const int dir, string &why)
  {
   long mode = SymbolInfoInteger(sym, SYMBOL_TRADE_MODE);
   if(mode == SYMBOL_TRADE_MODE_FULL)
      return true;
   if(mode == SYMBOL_TRADE_MODE_LONGONLY && dir > 0)
      return true;
   if(mode == SYMBOL_TRADE_MODE_SHORTONLY && dir < 0)
      return true;
   why = "symbol trade mode does not allow this open: " + TradeModeName(mode);
   return false;
  }

string OrderTypeName(const long t)
  {
   if(t == ORDER_TYPE_BUY_LIMIT)
      return "buy_limit";
   if(t == ORDER_TYPE_SELL_LIMIT)
      return "sell_limit";
   if(t == ORDER_TYPE_BUY_STOP)
      return "buy_stop";
   if(t == ORDER_TYPE_SELL_STOP)
      return "sell_stop";
   if(t == ORDER_TYPE_BUY_STOP_LIMIT)
      return "buy_stop_limit";
   if(t == ORDER_TYPE_SELL_STOP_LIMIT)
      return "sell_stop_limit";
   if(t == ORDER_TYPE_BUY)
      return "buy";
   if(t == ORDER_TYPE_SELL)
      return "sell";
   return "unknown";
  }

bool IsPendingType(const long t)
  {
   return (t == ORDER_TYPE_BUY_LIMIT || t == ORDER_TYPE_SELL_LIMIT || t == ORDER_TYPE_BUY_STOP ||
           t == ORDER_TYPE_SELL_STOP || t == ORDER_TYPE_BUY_STOP_LIMIT || t == ORDER_TYPE_SELL_STOP_LIMIT);
  }

//+------------------------------------------------------------------+
//| Pozisyon / emir yardımcıları (magic filtresi, tüm semboller)     |
//+------------------------------------------------------------------+
//--- bu EA'nın yönettiği magic: köprü magic'i ya da çekirdeğin bildirdiği bot/strateji magic'i
bool IsOurMagic(const long m)
  {
   if(m == MagicNumber)
      return true;
   for(int i = 0; i < g_botMagicCount; i++)
      if(g_botMagics[i] == m)
         return true;
   return false;
  }

//--- magic < 0: bizim olan her magic; aksi halde tam o magic
int CollectMagicPositions(ulong &tickets[], const string sym, const long magic)
  {
   ArrayResize(tickets, 0);
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0)
         continue;
      long m = PositionGetInteger(POSITION_MAGIC);
      if(magic < 0 ? !IsOurMagic(m) : (m != magic))
         continue;
      if(sym != "" && PositionGetString(POSITION_SYMBOL) != sym)
         continue;
      ArrayResize(tickets, n + 1, 16);
      tickets[n] = t;
      n++;
     }
   return n;
  }

int CollectOurPositions(ulong &tickets[], const string sym)
  {
   ArrayResize(tickets, 0);
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0)
         continue;
      if(PositionGetInteger(POSITION_MAGIC) != MagicNumber)
         continue;
      if(sym != "" && PositionGetString(POSITION_SYMBOL) != sym)
         continue;
      ArrayResize(tickets, n + 1, 16);
      tickets[n] = t;
      n++;
     }
   return n;
  }

//--- bilet bizim pozisyonumuz mu (seçili bırakır)
bool SelectOurPosition(const ulong ticket)
  {
   if(!PositionSelectByTicket(ticket))
      return false;
   return IsOurMagic(PositionGetInteger(POSITION_MAGIC));
  }

//--- bilet bizim bekleyen emrimiz mi (seçili bırakır)
bool SelectOurOrder(const ulong ticket)
  {
   if(!OrderSelect(ticket))
      return false;
   return (IsOurMagic(OrderGetInteger(ORDER_MAGIC)) && IsPendingType(OrderGetInteger(ORDER_TYPE)));
  }

int KnownIndex(const ulong t)
  {
   for(int i = 0; i < g_knownCount; i++)
      if(g_known[i] == t)
         return i;
   return -1;
  }

bool IsKnownTicket(const ulong t)
  {
   return (KnownIndex(t) >= 0);
  }

void AddKnownTicket(const ulong t)
  {
   if(t == 0 || KnownIndex(t) >= 0)
      return;
   if(g_knownCount >= MAX_KNOWN_TICKETS)
     {
      for(int i = 1; i < g_knownCount; i++)
         g_known[i - 1] = g_known[i];
      g_knownCount--;
     }
   ArrayResize(g_known, g_knownCount + 1, 32);
   g_known[g_knownCount] = t;
   g_knownCount++;
  }

void RefreshKnown()
  {
   ulong tickets[];
   int n = CollectMagicPositions(tickets, "", -1);
   for(int i = 0; i < n; i++)
      AddKnownTicket(tickets[i]);
  }

//+------------------------------------------------------------------+
//| Dosya yardımcıları (MQL5/Files)                                  |
//| Önce .tmp yazılır, sonra yerine taşınır.                         |
//+------------------------------------------------------------------+
bool WriteLines(const string fname, const string &lines[], const int count)
  {
   string tmp = fname + ".tmp";
   ResetLastError();
   int h = FileOpen(tmp, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE)
     {
      PrintFormat("file write failed: %s (error %d)", tmp, GetLastError());
      return false;
     }
   for(int i = 0; i < count; i++)
      FileWriteString(h, lines[i] + "\r\n");
   FileFlush(h);
   FileClose(h);
   ResetLastError();
   if(!FileMove(tmp, 0, fname, FILE_REWRITE))
     {
      PrintFormat("file move failed: %s -> %s (error %d)", tmp, fname, GetLastError());
      return false;
     }
   return true;
  }

int ReadLines(const string fname, string &lines[])
  {
   ArrayResize(lines, 0);
   if(!FileIsExist(fname))
      return 0;
   ResetLastError();
   int h = FileOpen(fname, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
     {
      PrintFormat("file read failed: %s (error %d)", fname, GetLastError());
      return 0;
     }
   int n = 0;
   while(!FileIsEnding(h) && !IsStopped())
     {
      string line = FileReadString(h);
      StringTrimLeft(line);
      StringTrimRight(line);
      if(StringLen(line) == 0)
         continue;
      ArrayResize(lines, n + 1, 64);
      lines[n] = line;
      n++;
     }
   FileClose(h);
   return n;
  }

//+------------------------------------------------------------------+
//| Olay kuyruğu                                                     |
//+------------------------------------------------------------------+
void SaveEvents()
  {
   WriteLines(g_eventFile, g_events, g_eventCount);
  }

void DropEvents(const int n)
  {
   int k = (n < g_eventCount) ? n : g_eventCount;
   if(k <= 0)
      return;
   for(int i = k; i < g_eventCount; i++)
      g_events[i - k] = g_events[i];
   g_eventCount -= k;
   ArrayResize(g_events, g_eventCount);
  }

void PushEvent(const string json)
  {
   if(g_eventCount >= MAX_EVENTS)
     {
      PrintFormat("event queue full (%d), dropping oldest: %s", MAX_EVENTS, g_events[0]);
      DropEvents(1);
      g_eventsDropped++;
     }
   ArrayResize(g_events, g_eventCount + 1, 64);
   g_events[g_eventCount] = json;
   g_eventCount++;
   SaveEvents();
  }

void LoadEvents()
  {
   string lines[];
   int n = ReadLines(g_eventFile, lines);
   g_eventCount = 0;
   ArrayResize(g_events, 0);
   for(int i = 0; i < n; i++)
     {
      if(StringGetCharacter(lines[i], 0) != '{')
         continue;
      if(g_eventCount >= MAX_EVENTS)
         break;
      ArrayResize(g_events, g_eventCount + 1, 64);
      g_events[g_eventCount] = lines[i];
      g_eventCount++;
     }
   if(g_eventCount > 0)
      PrintFormat("restored %d queued event(s)", g_eventCount);
  }

//+------------------------------------------------------------------+
//| Uygulanmış komut kaydı (cmd_id;durum)                            |
//+------------------------------------------------------------------+
void SaveCmdStore()
  {
   string lines[];
   ArrayResize(lines, g_cmdCount);
   for(int i = 0; i < g_cmdCount; i++)
      lines[i] = IntegerToString(g_cmdIds[i]) + ";" + IntegerToString(g_cmdStatus[i]);
   WriteLines(g_cmdFile, lines, g_cmdCount);
  }

void LoadCmdStore()
  {
   string lines[];
   int n = ReadLines(g_cmdFile, lines);
   g_cmdCount = 0;
   ArrayResize(g_cmdIds, 0);
   ArrayResize(g_cmdStatus, 0);
   for(int i = 0; i < n; i++)
     {
      string parts[];
      if(StringSplit(lines[i], ';', parts) != 2)
         continue;
      long id = StringToInteger(parts[0]);
      int st = (int)StringToInteger(parts[1]);
      if(id <= 0 || st < CMD_FAILED || st > CMD_PENDING)
         continue;
      ArrayResize(g_cmdIds, g_cmdCount + 1, 32);
      ArrayResize(g_cmdStatus, g_cmdCount + 1, 32);
      g_cmdIds[g_cmdCount] = id;
      g_cmdStatus[g_cmdCount] = st;
      g_cmdCount++;
     }
//--- en yeni MAX_CMD_HISTORY kayıt kalsın
   if(g_cmdCount > MAX_CMD_HISTORY)
     {
      int drop = g_cmdCount - MAX_CMD_HISTORY;
      for(int i = drop; i < g_cmdCount; i++)
        {
         g_cmdIds[i - drop] = g_cmdIds[i];
         g_cmdStatus[i - drop] = g_cmdStatus[i];
        }
      g_cmdCount = MAX_CMD_HISTORY;
      ArrayResize(g_cmdIds, g_cmdCount);
      ArrayResize(g_cmdStatus, g_cmdCount);
     }
   for(int i = 0; i < g_cmdCount; i++)
      if(g_cmdStatus[i] == CMD_PENDING)
         PrintFormat("WARNING: command %I64d was interrupted during execution in a previous run; check positions", g_cmdIds[i]);
  }

int FindCmd(const long id)
  {
   for(int i = 0; i < g_cmdCount; i++)
      if(g_cmdIds[i] == id)
         return i;
   return -1;
  }

//--- durumu yaz ve dosyaya kaydet (işlemden ÖNCE CMD_PENDING yazılır)
void RecordCmd(const long id, const int status)
  {
   int idx = FindCmd(id);
   if(idx >= 0)
      g_cmdStatus[idx] = status;
   else
     {
      if(g_cmdCount >= MAX_CMD_HISTORY)
        {
         for(int i = 1; i < g_cmdCount; i++)
           {
            g_cmdIds[i - 1] = g_cmdIds[i];
            g_cmdStatus[i - 1] = g_cmdStatus[i];
           }
         g_cmdCount--;
        }
      ArrayResize(g_cmdIds, g_cmdCount + 1, 32);
      ArrayResize(g_cmdStatus, g_cmdCount + 1, 32);
      g_cmdIds[g_cmdCount] = id;
      g_cmdStatus[g_cmdCount] = status;
      g_cmdCount++;
     }
   SaveCmdStore();
  }

string EvAck(const long cmdId, const bool ok, const string message)
  {
   return "{\"type\":\"ack\",\"cmd_id\":" + JsonInt(cmdId) + ",\"ok\":" + JsonBool(ok) +
          ",\"message\":" + JsonStr(message) + "}";
  }

string EvError(const long cmdId, const string message)
  {
   return "{\"type\":\"error\",\"cmd_id\":" + JsonInt(cmdId) + ",\"message\":" + JsonStr(message) +
          ",\"time\":" + JsonInt((long)TimeGMT()) + "}";
  }

//+------------------------------------------------------------------+
//| Emir kontrolleri                                                 |
//+------------------------------------------------------------------+
//--- SL/TP referans fiyatın doğru tarafında ve SYMBOL_TRADE_STOPS_LEVEL uzaklığında mı (0 = yok)
//--- dir > 0: alış (referans: piyasada bid, bekleyende emir fiyatı), dir < 0: satış
bool CheckStopsAt(const string sym, const int dir, const double sl, const double tp, const double ref, string &why)
  {
   double level = (double)SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL) * SymPoint(sym);
   if(dir > 0)
     {
      if(sl > 0.0 && (sl >= ref || ref - sl < level))
        {
         why = "sl " + PxS(sym, sl) + " invalid for buy at " + PxS(sym, ref) + " (stops level " + DoubleToString(level, SymDigits(sym)) + ")";
         return false;
        }
      if(tp > 0.0 && (tp <= ref || tp - ref < level))
        {
         why = "tp " + PxS(sym, tp) + " invalid for buy at " + PxS(sym, ref) + " (stops level " + DoubleToString(level, SymDigits(sym)) + ")";
         return false;
        }
     }
   else
     {
      if(sl > 0.0 && (sl <= ref || sl - ref < level))
        {
         why = "sl " + PxS(sym, sl) + " invalid for sell at " + PxS(sym, ref) + " (stops level " + DoubleToString(level, SymDigits(sym)) + ")";
         return false;
        }
      if(tp > 0.0 && (tp >= ref || ref - tp < level))
        {
         why = "tp " + PxS(sym, tp) + " invalid for sell at " + PxS(sym, ref) + " (stops level " + DoubleToString(level, SymDigits(sym)) + ")";
         return false;
        }
     }
   return true;
  }

//--- yeni SL mevcut SL'den daha iyi mi (BUY: yukarı, SELL: aşağı)
bool SlImproves(const string sym, const long ptype, const double cur, const double target)
  {
   double pt = SymPoint(sym);
   if(cur <= 0.0)
      return true;
   if(ptype == POSITION_TYPE_BUY)
      return (target > cur + pt * 0.5);
   return (target < cur - pt * 0.5);
  }

//+------------------------------------------------------------------+
//| İşlem gönderme                                                   |
//+------------------------------------------------------------------+
//--- tek piyasa emri; requote/fiyat değişti durumunda bir kez yeniden dener
bool SendMarketOrder(const string sym, const int dir, const double vol, const double sl, const double tp,
                     const string comment, ulong &ticket, double &price, double &filled, string &err)
  {
   ticket = 0;
   price = 0.0;
   filled = 0.0;
   for(int attempt = 0; attempt < 2; attempt++)
     {
      MqlTick t;
      if(!SymbolInfoTick(sym, t) || t.bid <= 0.0 || t.ask <= 0.0)
        {
         err = "no price for " + sym;
         return false;
        }
      string why = "";
      if(!CheckStopsAt(sym, dir, sl, tp, (dir > 0) ? t.bid : t.ask, why))
        {
         err = why;
         return false;
        }
      double px = (dir > 0) ? t.ask : t.bid;
      ResetLastError();
      bool sent = (dir > 0) ? g_trade.Buy(vol, sym, px, sl, tp, comment)
                  : g_trade.Sell(vol, sym, px, sl, tp, comment);
      uint rc = g_trade.ResultRetcode();
      if(sent && IsDealSuccess(rc))
        {
         //--- pozisyon bileti: anlaşmanın DEAL_POSITION_ID'si (netting'de emir bileti pozisyon bileti DEĞİLDİR)
         ticket = g_trade.ResultOrder();
         ulong dealTicket = g_trade.ResultDeal();
         if(dealTicket > 0 && HistoryDealSelect(dealTicket))
           {
            ulong posId = (ulong)HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID);
            if(posId > 0)
               ticket = posId;
           }
         filled = g_trade.ResultVolume();
         if(filled <= 0.0)
            filled = vol;
         price = g_trade.ResultPrice();
         if(ticket > 0 && PositionSelectByTicket(ticket))
           {
            double po = PositionGetDouble(POSITION_PRICE_OPEN);
            if(po > 0.0)
               price = po;
           }
         if(price <= 0.0)
            price = px;
         return true;
        }
      err = StringFormat("%u %s (last error %d)", rc, g_trade.ResultRetcodeDescription(), GetLastError());
      if(attempt == 0 && IsRequote(rc))
        {
         PrintFormat("open %s %s: requote (%s), retrying once", sym, comment, err);
         continue;
        }
      return false;
     }
   return false;
  }

//--- pozisyonu tamamen kapat; zaten kapanmışsa başarılı sayılır
bool ClosePosition(const ulong ticket, ulong &deal, string &err)
  {
   deal = 0;
   for(int attempt = 0; attempt < 2; attempt++)
     {
      if(!PositionSelectByTicket(ticket))
         return true;
      string sym = PositionGetString(POSITION_SYMBOL);
      //--- kapanış anlaşması pozisyonun KENDİ magic'iyle yazılsın (bot zararı bot magic'ine düşsün)
      g_trade.SetExpertMagicNumber((ulong)PositionGetInteger(POSITION_MAGIC));
      g_trade.SetTypeFilling(PickFillingS(sym));
      g_trade.SetDeviationInPoints(CLOSE_DEVIATION_PTS);
      ResetLastError();
      bool sent = g_trade.PositionClose(ticket);
      uint rc = g_trade.ResultRetcode();
      if(sent && IsDealSuccess(rc))
        {
         deal = g_trade.ResultDeal();
         return true;
        }
      if(rc == RETCODE_POSITION_CLOSED)
         return true;
      err = StringFormat("close #%I64u: %u %s (last error %d)", ticket, rc, g_trade.ResultRetcodeDescription(), GetLastError());
      if(attempt == 0 && IsRequote(rc))
         continue;
      return false;
     }
   return false;
  }

//--- kısmi kapama: pozisyon biletli ters işlem (hedging ve netting'de yeni pozisyon açmaz)
bool PartialClose(const ulong ticket, const double volume, ulong &deal, string &err)
  {
   deal = 0;
   for(int attempt = 0; attempt < 2; attempt++)
     {
      if(!PositionSelectByTicket(ticket))
        {
         err = "position #" + IntegerToString((long)ticket) + " not found";
         return false;
        }
      string sym = PositionGetString(POSITION_SYMBOL);
      double posVol = PositionGetDouble(POSITION_VOLUME);
      if(volume <= 0.0 || volume > posVol + 1e-9)
        {
         err = "partial close volume " + DoubleToString(volume, VolDigitsS(sym)) + " exceeds position volume " + DoubleToString(posVol, VolDigitsS(sym));
         return false;
        }
      long ptype = PositionGetInteger(POSITION_TYPE);
      MqlTick t;
      if(!SymbolInfoTick(sym, t) || t.bid <= 0.0 || t.ask <= 0.0)
        {
         err = "no price for " + sym;
         return false;
        }
      MqlTradeRequest req;
      MqlTradeResult  res;
      ZeroMemory(req);
      ZeroMemory(res);
      req.action       = TRADE_ACTION_DEAL;
      req.symbol       = sym;
      req.position     = ticket;
      req.volume       = volume;
      req.magic        = (ulong)PositionGetInteger(POSITION_MAGIC);   // pozisyonun kendi magic'i
      req.deviation    = CLOSE_DEVIATION_PTS;
      req.type_filling = PickFillingS(sym);
      req.type         = (ptype == POSITION_TYPE_BUY) ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
      req.price        = (ptype == POSITION_TYPE_BUY) ? t.bid : t.ask;
      req.comment      = "kb:partial";
      ResetLastError();
      bool sent = OrderSend(req, res);
      if(sent && IsDealSuccess(res.retcode))
        {
         deal = res.deal;
         return true;
        }
      err = StringFormat("partial close #%I64u: %u %s (last error %d)", ticket, res.retcode, res.comment, GetLastError());
      if(attempt == 0 && IsRequote(res.retcode))
         continue;
      return false;
     }
   return false;
  }

bool ModifyPosition(const ulong ticket, const double sl, const double tp, string &err)
  {
   ResetLastError();
   bool sent = g_trade.PositionModify(ticket, sl, tp);
   uint rc = g_trade.ResultRetcode();
   //--- NO_CHANGES'te OrderSend false döner; yine de başarı sayılır
   if((sent && rc == TRADE_RETCODE_DONE) || rc == TRADE_RETCODE_NO_CHANGES)
      return true;
   err = StringFormat("modify #%I64u: %u %s (last error %d)", ticket, rc, g_trade.ResultRetcodeDescription(), GetLastError());
   return false;
  }

//+------------------------------------------------------------------+
//| Komut: OPEN (piyasa / limit / stop)                              |
//+------------------------------------------------------------------+
bool ExecOpen(CJsonDoc &doc, const int cmd, const long cmdId, string &msg, string &extra)
  {
   extra = "";
   string sym = "", dirStr = "", order = "";
   if(!doc.GetString(cmd, "symbol", sym) || sym == "")
     {
      msg = "missing symbol";
      return false;
     }
   if(!doc.GetString(cmd, "direction", dirStr) || (dirStr != "buy" && dirStr != "sell"))
     {
      msg = "missing or invalid direction";
      return false;
     }
   if(!doc.GetString(cmd, "order", order))
      order = "market";
   if(order != "market" && order != "limit" && order != "stop")
     {
      msg = "invalid order type: " + order;
      return false;
     }
   int dir = (dirStr == "buy") ? 1 : -1;
   double vol = 0.0, price = 0.0, sl = 0.0, tp = 0.0, maxDev = 0.0;
   if(!doc.GetNumber(cmd, "volume", vol) || vol <= 0.0)
     {
      msg = "missing or invalid volume";
      return false;
     }
   doc.GetNumber(cmd, "price", price);
   doc.GetNumber(cmd, "sl", sl);
   doc.GetNumber(cmd, "tp", tp);
   doc.GetNumber(cmd, "max_deviation", maxDev);
   if(sl < 0.0 || tp < 0.0 || price < 0.0 || maxDev < 0.0)
     {
      msg = "negative price field";
      return false;
     }
   if(maxDev > 0.0 && SymbolSelect(sym, true) && SymPoint(sym) > 0.0 &&
      MathRound(maxDev / SymPoint(sym)) > MAX_OPEN_DEVIATION_PTS)
     {
      msg = "max_deviation exceeds " + IntegerToString(MAX_OPEN_DEVIATION_PTS) + " points";
      return false;
     }
   if(!SymbolSelect(sym, true))
     {
      msg = "symbol '" + sym + "' not found on this server (check the suffix, e.g. XAUUSDm)";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   if(!SymbolAllowsOpen(sym, dir, why))
     {
      msg = why;
      return false;
     }
//--- hacim: adıma aşağı yuvarla, sınırlar
   double volMin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
   double volMax = SymbolInfoDouble(sym, SYMBOL_VOLUME_MAX);
   double v = NormalizeVolumeDownS(sym, vol);
   if(v <= 0.0 || v < volMin - 1e-9)
     {
      msg = "volume " + DoubleToString(vol, 8) + " is below the symbol minimum " + DoubleToString(volMin, VolDigitsS(sym));
      return false;
     }
   if(volMax > 0.0 && v > volMax + 1e-9)
     {
      msg = "volume " + DoubleToString(v, VolDigitsS(sym)) + " exceeds the symbol maximum " + DoubleToString(volMax, VolDigitsS(sym));
      return false;
     }
   if(sl > 0.0)
      sl = NormPriceS(sym, sl);
   if(tp > 0.0)
      tp = NormPriceS(sym, tp);
   MqlTick t;
   if(!SymbolInfoTick(sym, t) || t.bid <= 0.0 || t.ask <= 0.0)
     {
      msg = "no price for " + sym;
      return false;
     }
//--- marjin: serbest marjının en fazla MARGIN_SHARE'i
   ENUM_ORDER_TYPE mtype = (dir > 0) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double refPx = (order == "market") ? ((dir > 0) ? t.ask : t.bid) : NormPriceS(sym, price);
   double need = 0.0;
   ResetLastError();
   if(!OrderCalcMargin(mtype, sym, v, refPx, need))
     {
      msg = "OrderCalcMargin failed (error " + IntegerToString(GetLastError()) + ")";
      return false;
     }
   double freeMargin = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
   if(need > freeMargin * MARGIN_SHARE)
     {
      msg = "required margin " + DoubleToString(need, 2) + " exceeds 50% of free margin " + DoubleToString(freeMargin, 2);
      return false;
     }
//--- strateji emirleri kendi magic'iyle açılır (isteğe bağlı alan; yalnız çekirdeğin bildirdiği magic'ler)
   long orderMagic = 0;
   doc.GetLong(cmd, "magic", orderMagic);
   if(orderMagic <= 0)
      orderMagic = MagicNumber;
   if(!IsOurMagic(orderMagic))
     {
      msg = "magic " + IntegerToString(orderMagic) + " is not managed by this EA";
      return false;
     }
//--- netting hesapta sembolde başka magic'li (elle açılmış = 0 dahil) pozisyon varsa ters/aynı yönlü emir onu
//--- değiştirir ya da tersine çevirir ve "bizim" yapar: reddet
   if(!IsHedging())
      for(int i = PositionsTotal() - 1; i >= 0; i--)
        {
         ulong pt = PositionGetTicket(i);
         if(pt == 0 || PositionGetString(POSITION_SYMBOL) != sym)
            continue;
         long pm = PositionGetInteger(POSITION_MAGIC);
         if(pm != orderMagic)
           {
            msg = "netting_foreign_position: " + sym + " already has position #" + IntegerToString((long)pt) +
                  " with magic " + IntegerToString(pm) + "; refused on a netting account";
            return false;
           }
        }
   g_trade.SetExpertMagicNumber((ulong)orderMagic);
   string comment = "kb:" + IntegerToString(cmdId % 1000000000);
//--- piyasa emri
   if(order == "market")
     {
      g_trade.SetTypeFilling(PickFillingS(sym));
      g_trade.SetDeviationInPoints(DeviationPointsS(sym, maxDev));
      ulong ticket = 0;
      double fillPx = 0.0, filled = 0.0;
      string err = "";
      if(!SendMarketOrder(sym, dir, v, sl, tp, comment, ticket, fillPx, filled, err))
        {
         msg = "open failed: " + err;
         return false;
        }
      AddKnownTicket(ticket);
      PrintFormat("cmd %I64d: opened %s %s %s @ %s sl=%s tp=%s ticket=%I64u", cmdId, dirStr,
                  DoubleToString(filled, VolDigitsS(sym)), sym, PxS(sym, fillPx), PxS(sym, sl), PxS(sym, tp), ticket);
      extra = "{\"type\":\"opened\",\"cmd_id\":" + JsonInt(cmdId) + ",\"ticket\":" + JsonInt((long)ticket) +
              ",\"symbol\":" + JsonStr(sym) + ",\"side\":" + JsonStr(dirStr) +
              ",\"volume\":" + JsonNum(filled, VolDigitsS(sym)) + ",\"price\":" + JsonNum(fillPx, SymDigits(sym)) +
              ",\"sl\":" + JsonNum(sl, SymDigits(sym)) + ",\"tp\":" + JsonNum(tp, SymDigits(sym)) + "}";
      msg = "";
      return true;
     }
//--- bekleyen emir: fiyat doğru tarafta mı (alış limit < ask < alış stop; satış stop < bid < satış limit)
   double px = NormPriceS(sym, price);
   if(px <= 0.0)
     {
      msg = "pending order needs a price";
      return false;
     }
   double level = (double)SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL) * SymPoint(sym);
   ENUM_ORDER_TYPE otype = ORDER_TYPE_BUY_LIMIT;
   if(dir > 0 && order == "limit")
     {
      otype = ORDER_TYPE_BUY_LIMIT;
      if(px > t.ask - level)
        {
         msg = "buy limit price " + PxS(sym, px) + " must be below ask " + PxS(sym, t.ask);
         return false;
        }
     }
   else
      if(dir > 0 && order == "stop")
        {
         otype = ORDER_TYPE_BUY_STOP;
         if(px < t.ask + level)
           {
            msg = "buy stop price " + PxS(sym, px) + " must be above ask " + PxS(sym, t.ask);
            return false;
           }
        }
      else
         if(dir < 0 && order == "limit")
           {
            otype = ORDER_TYPE_SELL_LIMIT;
            if(px < t.bid + level)
              {
               msg = "sell limit price " + PxS(sym, px) + " must be above bid " + PxS(sym, t.bid);
               return false;
              }
           }
         else
           {
            otype = ORDER_TYPE_SELL_STOP;
            if(px > t.bid - level)
              {
               msg = "sell stop price " + PxS(sym, px) + " must be below bid " + PxS(sym, t.bid);
               return false;
              }
           }
   if(!CheckStopsAt(sym, dir, sl, tp, px, why))
     {
      msg = why;
      return false;
     }
//--- çoğu aracı kurumda bekleyen emir RETURN doldurma ister; reddedilirse sembolün tipiyle bir kez daha
   bool placed = false;
   uint rc = 0;
   for(int attempt = 0; attempt < 2 && !placed; attempt++)
     {
      g_trade.SetTypeFilling(attempt == 0 ? ORDER_FILLING_RETURN : PickFillingS(sym));
      ResetLastError();
      bool sent = g_trade.OrderOpen(sym, otype, v, 0.0, px, sl, tp, ORDER_TIME_GTC, 0, comment);
      rc = g_trade.ResultRetcode();
      placed = sent && IsDealSuccess(rc);
      if(!placed && rc != RETCODE_INVALID_FILL)
         break;
     }
   if(!placed)
     {
      msg = StringFormat("pending order failed: %u %s (last error %d)", rc, g_trade.ResultRetcodeDescription(), GetLastError());
      return false;
     }
   ulong oticket = g_trade.ResultOrder();
   PrintFormat("cmd %I64d: placed %s %s %s @ %s sl=%s tp=%s order=%I64u", cmdId, OrderTypeName(otype),
               DoubleToString(v, VolDigitsS(sym)), sym, PxS(sym, px), PxS(sym, sl), PxS(sym, tp), oticket);
   extra = "{\"type\":\"placed\",\"cmd_id\":" + JsonInt(cmdId) + ",\"ticket\":" + JsonInt((long)oticket) +
           ",\"symbol\":" + JsonStr(sym) + ",\"side\":" + JsonStr(dirStr) +
           ",\"order_type\":" + JsonStr(OrderTypeName(otype)) +
           ",\"volume\":" + JsonNum(v, VolDigitsS(sym)) + ",\"price\":" + JsonNum(px, SymDigits(sym)) +
           ",\"sl\":" + JsonNum(sl, SymDigits(sym)) + ",\"tp\":" + JsonNum(tp, SymDigits(sym)) + "}";
   msg = "";
   return true;
  }

//+------------------------------------------------------------------+
//| Komut: CLOSE / CLOSE_PARTIAL                                     |
//+------------------------------------------------------------------+
bool ExecClose(CJsonDoc &doc, const int cmd, const bool partial, string &msg)
  {
   long t = 0;
   if(!doc.GetLong(cmd, "ticket", t) || t <= 0)
     {
      msg = "missing ticket";
      return false;
     }
   ulong ticket = (ulong)t;
   if(!SelectOurPosition(ticket))
     {
      msg = "position #" + IntegerToString(t) + " not found or not opened by this EA (magic)";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   string sym = PositionGetString(POSITION_SYMBOL);
   double posVol = PositionGetDouble(POSITION_VOLUME);
   ulong deal = 0;
   string err = "";
   if(partial)
     {
      double vol = 0.0;
      if(!doc.GetNumber(cmd, "volume", vol) || vol <= 0.0)
        {
         msg = "missing or invalid volume";
         return false;
        }
      double v = NormalizeVolumeDownS(sym, vol);
      double volMin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
      if(v < volMin - 1e-9)
        {
         msg = "partial volume is below the symbol minimum " + DoubleToString(volMin, VolDigitsS(sym));
         return false;
        }
      if(v > posVol + 1e-9)
        {
         msg = "partial volume " + DoubleToString(v, VolDigitsS(sym)) + " exceeds position volume " + DoubleToString(posVol, VolDigitsS(sym));
         return false;
        }
      if(v < posVol - 1e-9)
        {
         if(posVol - v < volMin - 1e-9)
           {
            msg = "remaining volume would be below the symbol minimum; close fully instead";
            return false;
           }
         if(!PartialClose(ticket, v, deal, err))
           {
            msg = err;
            return false;
           }
         msg = "closed " + DoubleToString(v, VolDigitsS(sym)) + " of " + DoubleToString(posVol, VolDigitsS(sym));
         return true;
        }
     }
   if(!ClosePosition(ticket, deal, err))
     {
      msg = err;
      return false;
     }
   msg = "";
   return true;
  }

//+------------------------------------------------------------------+
//| Komut: CLOSE_ALL (isteğe bağlı sembol)                           |
//+------------------------------------------------------------------+
bool ExecCloseAll(CJsonDoc &doc, const int cmd, string &msg)
  {
   string sym = "";
   doc.GetString(cmd, "symbol", sym);
//--- isteğe bağlı: tek bir bot/strateji magic'i (kill-switch) ve o magic'in bekleyen emirlerini sil
   long magic = 0;
   bool cancelPending = false;
   bool kill = false;
   bool hasMagic = doc.GetLong(cmd, "magic", magic);
   doc.GetBool(cmd, "cancel_pending", cancelPending);
   doc.GetBool(cmd, "kill", kill);
//--- alan VARSA pozitif olmalı: "magic":0 köprü/elle işlem magic'ine DÜŞMEZ (kill-switch elle pozisyonu kapatmasın)
   if(hasMagic && magic <= 0)
     {
      msg = "CLOSE_ALL with magic <= 0 refused";
      return false;
     }
   if(!hasMagic)
      magic = MagicNumber;
   if(kill && magic == MagicNumber)
     {
      msg = "kill-switch CLOSE_ALL must not target the bridge/manual magic";
      return false;
     }
   if(!IsOurMagic(magic))
     {
      msg = "magic " + IntegerToString(magic) + " is not managed by this EA";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   int closed = 0;            // ClosePosition her pozisyonu kendi magic'iyle kapatır
   string lastErr = "";
   for(int pass = 0; pass < 3 && !IsStopped(); pass++)
     {
      ulong tickets[];
      int n = CollectMagicPositions(tickets, sym, magic);
      if(n == 0)
         break;
      for(int i = 0; i < n; i++)
        {
         ulong deal = 0;
         string err = "";
         if(ClosePosition(tickets[i], deal, err))
            closed++;
         else
           {
            lastErr = err;
            PrintFormat("CLOSE_ALL: %s", err);
           }
        }
      Sleep(300);   // pozisyon listesinin güncellenmesi için kısa bekleme
     }
   int cancelled = 0;
   if(cancelPending)
      for(int i = OrdersTotal() - 1; i >= 0; i--)
        {
         ulong ot = OrderGetTicket(i);
         if(ot == 0 || OrderGetInteger(ORDER_MAGIC) != magic || !IsPendingType(OrderGetInteger(ORDER_TYPE)))
            continue;
         if(sym != "" && OrderGetString(ORDER_SYMBOL) != sym)
            continue;
         if(g_trade.OrderDelete(ot))
            cancelled++;
        }
   ulong left[];
   int nleft = CollectMagicPositions(left, sym, magic);
   if(nleft > 0)
     {
      msg = IntegerToString(nleft) + " position(s) still open; last error: " + lastErr;
      return false;
     }
   if(closed == 0 && cancelled == 0 && sym != "")
     {
      //--- eşleşmeyen sembol başarı gibi görünmesin
      msg = "no positions for symbol " + sym;
      return false;
     }
   msg = (closed == 0) ? "no positions to close" : IntegerToString(closed) + " position(s) closed";
   if(cancelled > 0)
      msg += ", " + IntegerToString(cancelled) + " pending order(s) cancelled";
   return true;
  }

//+------------------------------------------------------------------+
//| Komut: MODIFY (pozisyon veya bekleyen emir; alan yoksa değişmez,  |
//| 0 = kaldır)                                                      |
//+------------------------------------------------------------------+
bool ExecModify(CJsonDoc &doc, const int cmd, string &msg)
  {
   long t = 0;
   if(!doc.GetLong(cmd, "ticket", t) || t <= 0)
     {
      msg = "missing ticket";
      return false;
     }
   ulong ticket = (ulong)t;
   double newSl = 0.0, newTp = 0.0;
   bool hasSl = doc.GetNumber(cmd, "sl", newSl);
   bool hasTp = doc.GetNumber(cmd, "tp", newTp);
   if(!hasSl && !hasTp)
     {
      msg = "nothing to modify (sl/tp missing)";
      return false;
     }
   if((hasSl && newSl < 0.0) || (hasTp && newTp < 0.0))
     {
      msg = "negative sl/tp";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   g_trade.SetExpertMagicNumber((ulong)MagicNumber);
   if(SelectOurPosition(ticket))
     {
      string sym = PositionGetString(POSITION_SYMBOL);
      long ptype = PositionGetInteger(POSITION_TYPE);
      double sl = hasSl ? ((newSl > 0.0) ? NormPriceS(sym, newSl) : 0.0) : PositionGetDouble(POSITION_SL);
      double tp = hasTp ? ((newTp > 0.0) ? NormPriceS(sym, newTp) : 0.0) : PositionGetDouble(POSITION_TP);
      MqlTick tk;
      if(!SymbolInfoTick(sym, tk) || tk.bid <= 0.0 || tk.ask <= 0.0)
        {
         msg = "no price for " + sym;
         return false;
        }
      int dir = (ptype == POSITION_TYPE_BUY) ? 1 : -1;
      if(!CheckStopsAt(sym, dir, sl, tp, (dir > 0) ? tk.bid : tk.ask, why))
        {
         msg = why;
         return false;
        }
      string err = "";
      if(!ModifyPosition(ticket, sl, tp, err))
        {
         msg = err;
         return false;
        }
      msg = "position #" + IntegerToString(t) + " sl=" + PxS(sym, sl) + " tp=" + PxS(sym, tp);
      return true;
     }
   if(SelectOurOrder(ticket))
     {
      string sym = OrderGetString(ORDER_SYMBOL);
      long otype = OrderGetInteger(ORDER_TYPE);
      if(otype == ORDER_TYPE_BUY_STOP_LIMIT || otype == ORDER_TYPE_SELL_STOP_LIMIT)
        {
         //--- OrderModify stoplimit fiyatını sıfırlar ve SL/TP referansı limit fiyatıdır: bu EA stop-limit değiştirmez
         msg = "stop-limit orders cannot be modified by this EA (#" + IntegerToString(t) + ")";
         return false;
        }
      double px = OrderGetDouble(ORDER_PRICE_OPEN);
      double sl = hasSl ? ((newSl > 0.0) ? NormPriceS(sym, newSl) : 0.0) : OrderGetDouble(ORDER_SL);
      double tp = hasTp ? ((newTp > 0.0) ? NormPriceS(sym, newTp) : 0.0) : OrderGetDouble(ORDER_TP);
      ENUM_ORDER_TYPE_TIME ttime = (ENUM_ORDER_TYPE_TIME)OrderGetInteger(ORDER_TYPE_TIME);
      datetime expiry = (datetime)OrderGetInteger(ORDER_TIME_EXPIRATION);
      int dir = (otype == ORDER_TYPE_BUY_LIMIT || otype == ORDER_TYPE_BUY_STOP || otype == ORDER_TYPE_BUY_STOP_LIMIT) ? 1 : -1;
      if(!CheckStopsAt(sym, dir, sl, tp, px, why))
        {
         msg = why;
         return false;
        }
      ResetLastError();
      bool sent = g_trade.OrderModify(ticket, px, sl, tp, ttime, expiry);
      uint rc = g_trade.ResultRetcode();
      if(!((sent && IsDealSuccess(rc)) || rc == TRADE_RETCODE_NO_CHANGES))
        {
         msg = StringFormat("modify order #%I64u: %u %s (last error %d)", ticket, rc, g_trade.ResultRetcodeDescription(), GetLastError());
         return false;
        }
      msg = "order #" + IntegerToString(t) + " sl=" + PxS(sym, sl) + " tp=" + PxS(sym, tp);
      return true;
     }
   msg = "#" + IntegerToString(t) + " is not an open position or pending order of this EA";
   return false;
  }

//+------------------------------------------------------------------+
//| Komut: CANCEL_PENDING                                            |
//+------------------------------------------------------------------+
bool ExecCancel(CJsonDoc &doc, const int cmd, string &msg)
  {
   long t = 0;
   if(!doc.GetLong(cmd, "ticket", t) || t <= 0)
     {
      msg = "missing ticket";
      return false;
     }
   ulong ticket = (ulong)t;
   if(!SelectOurOrder(ticket))
     {
      msg = "order #" + IntegerToString(t) + " is not a pending order of this EA (filled or cancelled already?)";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   ResetLastError();
   bool sent = g_trade.OrderDelete(ticket);
   uint rc = g_trade.ResultRetcode();
   if(!(sent && IsDealSuccess(rc)))
     {
      msg = StringFormat("cancel #%I64u: %u %s (last error %d)", ticket, rc, g_trade.ResultRetcodeDescription(), GetLastError());
      return false;
     }
   msg = "";
   return true;
  }

//+------------------------------------------------------------------+
//| Komut: BREAKEVEN (ticket 0 = bu EA'nın tüm pozisyonları)         |
//+------------------------------------------------------------------+
bool ExecBreakeven(CJsonDoc &doc, const int cmd, string &msg)
  {
   long t = 0, bufPts = 0, beMagic = 0;
   doc.GetLong(cmd, "ticket", t);
   doc.GetLong(cmd, "buffer_points", bufPts);
   doc.GetLong(cmd, "magic", beMagic);
   if(t < 0 || bufPts < 0 || beMagic < 0)
     {
      msg = "invalid ticket, buffer_points or magic";
      return false;
     }
//--- tek ticket da, "hepsi" de yalnız AÇIKÇA verilen magic'e (yoksa köprü magic'ine) dokunur
   if(beMagic == 0)
      beMagic = MagicNumber;
   if(!IsOurMagic(beMagic))
     {
      msg = "magic " + IntegerToString(beMagic) + " is not managed by this EA";
      return false;
     }
   string why = "";
   if(!TradeAllowed(why))
     {
      msg = "trade not allowed: " + why;
      return false;
     }
   ulong tickets[];
   int n = 0;
   if(t > 0)
     {
      if(!PositionSelectByTicket((ulong)t) || PositionGetInteger(POSITION_MAGIC) != beMagic)
        {
         msg = "position #" + IntegerToString(t) + " not found or not of magic " + IntegerToString(beMagic);
         return false;
        }
      ArrayResize(tickets, 1);
      tickets[0] = (ulong)t;
      n = 1;
     }
   else
      n = CollectMagicPositions(tickets, "", beMagic);
   if(n == 0)
     {
      msg = "no positions";
      return false;
     }
   int moved = 0, already = 0, skipped = 0;
   string lastWhy = "";
   for(int i = 0; i < n; i++)
     {
      if(!PositionSelectByTicket(tickets[i]))
         continue;
      string sym = PositionGetString(POSITION_SYMBOL);
      long ptype = PositionGetInteger(POSITION_TYPE);
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double curSl = PositionGetDouble(POSITION_SL);
      double curTp = PositionGetDouble(POSITION_TP);
      double buf = (double)bufPts * SymPoint(sym);
      double target = NormPriceS(sym, (ptype == POSITION_TYPE_BUY) ? open + buf : open - buf);
      if(!SlImproves(sym, ptype, curSl, target))
        {
         already++;
         continue;
        }
      MqlTick tk;
      if(!SymbolInfoTick(sym, tk) || tk.bid <= 0.0 || tk.ask <= 0.0)
        {
         skipped++;
         lastWhy = "no price for " + sym;
         continue;
        }
      int dir = (ptype == POSITION_TYPE_BUY) ? 1 : -1;
      if(!CheckStopsAt(sym, dir, target, curTp, (dir > 0) ? tk.bid : tk.ask, why))
        {
         skipped++;
         lastWhy = "#" + IntegerToString((long)tickets[i]) + ": price has not passed entry yet (" + why + ")";
         continue;
        }
      string err = "";
      if(ModifyPosition(tickets[i], target, curTp, err))
         moved++;
      else
        {
         skipped++;
         lastWhy = err;
        }
     }
   msg = IntegerToString(moved) + " moved, " + IntegerToString(already) + " already at/above entry, " +
         IntegerToString(skipped) + " skipped" + (lastWhy != "" ? ": " + lastWhy : "");
   return (moved > 0 || (skipped == 0 && already > 0));
  }

//+------------------------------------------------------------------+
//| Algo katmanı: bot grafikleri (ATTACH_EA / DETACH_EA / LIST_CHARTS) |
//| ve mum verisi (GET_BARS). Şablon biçimi ve ChartApplyTemplate      |
//| davranışı DOĞRULANMADI (docs/EA-EKLEME.md → ilk kurulum kontrolü). |
//+------------------------------------------------------------------+
string g_chartBots[];   // bot adı
long   g_chartIds[];    // o botun grafik kimliği
int    g_chartCount = 0;
string g_chartFile  = "";
//--- ATTACH_EA sonrası doğrulama: ChartApplyTemplate asenkron; EA dosyası yoksa true dönüp boş grafik bırakabilir
string   g_verBots[];
long     g_verIds[];
string   g_verExperts[];
datetime g_verDeadline[];
int      g_verCount = 0;
string   g_verFile  = "";   // doğrulama listesi kalıcı (yeniden başlatmada kaybolmasın)
#define VERIFY_TIMEOUT_SEC 20

ENUM_TIMEFRAMES TfFromString(const string tf, bool &ok)
  {
   ok = true;
   if(tf == "M1")  return PERIOD_M1;
   if(tf == "M5")  return PERIOD_M5;
   if(tf == "M15") return PERIOD_M15;
   if(tf == "M30") return PERIOD_M30;
   if(tf == "H1")  return PERIOD_H1;
   if(tf == "H4")  return PERIOD_H4;
   if(tf == "D1")  return PERIOD_D1;
   if(tf == "W1")  return PERIOD_W1;
   if(tf == "MN1") return PERIOD_MN1;
   ok = false;
   return PERIOD_H1;
  }

string TfName(const ENUM_TIMEFRAMES p)
  {
   if(p == PERIOD_M1)  return "M1";
   if(p == PERIOD_M5)  return "M5";
   if(p == PERIOD_M15) return "M15";
   if(p == PERIOD_M30) return "M30";
   if(p == PERIOD_H1)  return "H1";
   if(p == PERIOD_H4)  return "H4";
   if(p == PERIOD_D1)  return "D1";
   if(p == PERIOD_W1)  return "W1";
   if(p == PERIOD_MN1) return "MN1";
   return IntegerToString((int)p);
  }

bool ChartExists(const long id)
  {
   for(long c = ChartFirst(); c >= 0; c = ChartNext(c))
      if(c == id)
         return true;
   return false;
  }

void SaveChartMap()
  {
   string lines[];
   ArrayResize(lines, g_chartCount);
   for(int i = 0; i < g_chartCount; i++)
      lines[i] = g_chartBots[i] + ";" + IntegerToString(g_chartIds[i]);
   WriteLines(g_chartFile, lines, g_chartCount);
  }

void LoadChartMap()
  {
   string lines[];
   int n = ReadLines(g_chartFile, lines);
   g_chartCount = 0;
   ArrayResize(g_chartBots, 0);
   ArrayResize(g_chartIds, 0);
   for(int i = 0; i < n; i++)
     {
      string parts[];
      if(StringSplit(lines[i], ';', parts) != 2)
         continue;
      long id = StringToInteger(parts[1]);
      if(id == 0 || !ChartExists(id))
         continue;
      ArrayResize(g_chartBots, g_chartCount + 1, 8);
      ArrayResize(g_chartIds, g_chartCount + 1, 8);
      g_chartBots[g_chartCount] = parts[0];
      g_chartIds[g_chartCount] = id;
      g_chartCount++;
     }
  }

int ChartIndexByBot(const string bot)
  {
   for(int i = 0; i < g_chartCount; i++)
      if(g_chartBots[i] == bot)
         return i;
   return -1;
  }

void RemoveChartAt(const int idx)
  {
   if(idx < 0 || idx >= g_chartCount)
      return;
   for(int i = idx + 1; i < g_chartCount; i++)
     {
      g_chartBots[i - 1] = g_chartBots[i];
      g_chartIds[i - 1] = g_chartIds[i];
     }
   g_chartCount--;
   ArrayResize(g_chartBots, g_chartCount);
   ArrayResize(g_chartIds, g_chartCount);
   SaveChartMap();
  }

//--- doğrulama listesi: bot;chart_id;expert;deadline (TimeLocal saniyesi)
void SaveVerifications()
  {
   string lines[];
   ArrayResize(lines, g_verCount);
   for(int i = 0; i < g_verCount; i++)
      lines[i] = g_verBots[i] + ";" + IntegerToString(g_verIds[i]) + ";" + g_verExperts[i] + ";" +
                 IntegerToString((long)g_verDeadline[i]);
   WriteLines(g_verFile, lines, g_verCount);
  }

void LoadVerifications()
  {
   string lines[];
   int n = ReadLines(g_verFile, lines);
   g_verCount = 0;
   ArrayResize(g_verBots, 0);
   ArrayResize(g_verIds, 0);
   ArrayResize(g_verExperts, 0);
   ArrayResize(g_verDeadline, 0);
   for(int i = 0; i < n && g_verCount < MAX_BOT_CHARTS; i++)
     {
      string parts[];
      if(StringSplit(lines[i], ';', parts) != 4)
         continue;
      long id = StringToInteger(parts[1]);
      if(id == 0 || parts[0] == "" || parts[2] == "")
         continue;
      ArrayResize(g_verBots, g_verCount + 1, 4);
      ArrayResize(g_verIds, g_verCount + 1, 4);
      ArrayResize(g_verExperts, g_verCount + 1, 4);
      ArrayResize(g_verDeadline, g_verCount + 1, 4);
      g_verBots[g_verCount] = parts[0];
      g_verIds[g_verCount] = id;
      g_verExperts[g_verCount] = parts[2];
      g_verDeadline[g_verCount] = (datetime)StringToInteger(parts[3]);
      g_verCount++;
     }
  }

void RemoveVerAt(const int i)
  {
   if(i < 0 || i >= g_verCount)
      return;
   for(int k = i + 1; k < g_verCount; k++)
     {
      g_verBots[k - 1] = g_verBots[k];
      g_verIds[k - 1] = g_verIds[k];
      g_verExperts[k - 1] = g_verExperts[k];
      g_verDeadline[k - 1] = g_verDeadline[k];
     }
   g_verCount--;
   SaveVerifications();
  }

//--- DETACH sonrası bekleyen doğrulama silinir (yoksa grafik kapandı diye sahte ea_attach_failed üretilirdi)
void RemoveVerFor(const string bot, const long id)
  {
   int i = 0;
   while(i < g_verCount)
     {
      if((bot != "" && g_verBots[i] == bot) || (id != 0 && g_verIds[i] == id))
         RemoveVerAt(i);
      else
         i++;
     }
  }

bool IsMappedChart(const long id)
  {
   if(id == 0)
      return false;
   for(int i = 0; i < g_chartCount; i++)
      if(g_chartIds[i] == id)
         return true;
   return false;
  }

int LiveBotCharts()
  {
   int n = 0;
   for(int i = 0; i < g_chartCount; i++)
      if(ChartExists(g_chartIds[i]))
         n++;
   return n;
  }

//--- şablon gerçekten beyan edilen EA'yı ve magic'i mi yüklüyor: "name=<expert>" satırı ve
//--- <inputs> içinde adı "magic" içeren her girdi = beyan edilen magic
bool TemplateMatches(const string tpl, const string expert, const long magic, string &why)
  {
   why = "";
   string lines[];
   int n = StringSplit(tpl, '\n', lines);
   bool nameOk = false, inInputs = false;
   for(int i = 0; i < n; i++)
     {
      string ln = lines[i];
      StringTrimLeft(ln);
      StringTrimRight(ln);
      if(ln == "name=" + expert)
         nameOk = true;
      if(ln == "<inputs>")
        {
         inInputs = true;
         continue;
        }
      if(ln == "</inputs>")
        {
         inInputs = false;
         continue;
        }
      if(!inInputs)
         continue;
      int eq = StringFind(ln, "=");
      if(eq <= 0)
         continue;
      string key = StringSubstr(ln, 0, eq);
      string low = key;
      StringToLower(low);
      if(StringFind(low, "magic") < 0)
         continue;
      if(StringToInteger(StringSubstr(ln, eq + 1)) != magic)
        {
         why = "template input " + key + " does not match the declared magic " + IntegerToString(magic);
         return false;
        }
     }
   if(!nameOk)
     {
      why = "template does not load the declared expert '" + expert + "'";
      return false;
     }
   return true;
  }

string AccountKey()
  {
   return IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "|" + AccountInfoString(ACCOUNT_SERVER) + "|" +
          AccountTradeModeName();
  }

//--- BOT POLİTİKASI (sıkılaştırma): bot EA'lar bu EA'nın ModeAllows kontrolünden geçmeden kendi emirlerini açar.
//--- Mod izin vermiyorsa (mod bilinmiyor, demo modda gerçek hesap, live_ack yok) ya da hesap/sunucu/hesap türü
//--- değiştiyse TÜM bot grafikleri kapatılır ve bots_stopped olayı gönderilir. Yeniden başlatma Telegram onayı ister.
void EnforceBotPolicy(const string reason)
  {
   if(g_chartCount == 0)
      return;
   string names = "";
   int stopped = 0;
   for(int i = g_chartCount - 1; i >= 0; i--)
     {
      long id = g_chartIds[i];
      string bot = g_chartBots[i];
      if(id == ChartID())
         continue;
      if(ChartExists(id))
         ChartClose(id);
      RemoveVerFor(bot, id);
      if(stopped > 0)
         names += ",";
      names += JsonStr(bot);
      stopped++;
      RemoveChartAt(i);
     }
   if(stopped == 0)
      return;
   PushEvent("{\"type\":\"bots_stopped\",\"reason\":" + JsonStr(reason) + ",\"bots\":[" + names + "]}");
   PrintFormat("bot policy: %d bot chart(s) closed (%s)", stopped, reason);
  }

void CheckBotPolicy()
  {
   string key = AccountKey();
   string why = "";
   if(g_acctKey != "" && key != g_acctKey)
      EnforceBotPolicy("account changed: " + g_acctKey + " -> " + key);
   else
      if(!ModeAllows(why))
         EnforceBotPolicy("mode does not allow trading: " + why);
   g_acctKey = key;
  }

//--- grafik kimliği JSON'da metin: ~1.3e17, double'a (ve JavaScript sayısına) sığmaz
string BuildCharts()
  {
   string j = "[";
   int written = 0;
   for(long c = ChartFirst(); c >= 0; c = ChartNext(c))
     {
      string bot = "";
      for(int i = 0; i < g_chartCount; i++)
         if(g_chartIds[i] == c)
            bot = g_chartBots[i];
      if(written > 0)
         j += ",";
      j += "{\"id\":" + JsonStr(IntegerToString(c)) + ",\"symbol\":" + JsonStr(ChartSymbol(c)) +
           ",\"timeframe\":" + JsonStr(TfName(ChartPeriod(c))) +
           ",\"expert\":" + JsonStr(ChartGetString(c, CHART_EXPERT_NAME)) +
           ",\"bot\":" + JsonStr(bot) + ",\"self\":" + JsonBool(c == ChartID()) + "}";
      written++;
      if(written >= 50)
         break;
     }
   j += "]";
   return j;
  }

bool ExecListCharts(const long cmdId, string &msg, string &extra)
  {
   extra = "{\"type\":\"charts\",\"cmd_id\":" + JsonInt(cmdId) + ",\"charts\":" + BuildCharts() + "}";
   msg = "";
   return true;
  }

bool ExecAttach(CJsonDoc &doc, const int cmd, const long cmdId, string &msg, string &extra)
  {
   string bot = "", sym = "", tfs = "", tpl = "";
   long magic = 0;
   if(!doc.GetString(cmd, "bot", bot) || bot == "" || StringLen(bot) > 32 || StringFind(bot, ";") >= 0 ||
      StringFind(bot, "\\") >= 0 || StringFind(bot, "/") >= 0)
     {
      msg = "missing or invalid bot name";
      return false;
     }
   if(!doc.GetString(cmd, "symbol", sym) || !doc.GetString(cmd, "timeframe", tfs) ||
      !doc.GetString(cmd, "template", tpl) || tpl == "")
     {
      msg = "missing symbol, timeframe or template";
      return false;
     }
   doc.GetLong(cmd, "magic", magic);
   if(magic <= 0 || !IsOurMagic(magic) || magic == MagicNumber)
     {
      msg = "bot magic must be one of the core's bot_magics";
      return false;
     }
   bool tfOk = false;
   ENUM_TIMEFRAMES tf = TfFromString(tfs, tfOk);
   if(!tfOk)
     {
      msg = "invalid timeframe " + tfs;
      return false;
     }
   int existing = ChartIndexByBot(bot);
   if(existing >= 0 && ChartExists(g_chartIds[existing]))
     {
      msg = "bot already attached on chart " + IntegerToString(g_chartIds[existing]);
      return false;
     }
   if(LiveBotCharts() >= MAX_BOT_CHARTS)
     {
      msg = "too many bot charts (max " + IntegerToString(MAX_BOT_CHARTS) + ")";
      return false;
     }
   string expert = "";
   if(!doc.GetString(cmd, "expert", expert) || expert == "")
     {
      msg = "missing expert name; refused (verification needs it)";
      return false;
     }
   string tplWhy = "";
   if(!TemplateMatches(tpl, expert, magic, tplWhy))
     {
      msg = tplWhy;
      return false;
     }
   if(!SymbolSelect(sym, true))
     {
      msg = "symbol '" + sym + "' not found";
      return false;
     }
//--- şablon MQL5\Files altına yazılır (EA'nın yazabildiği tek yer); "\Files\..." yolu MQL5 klasörüne görelidir
   string fname = "kb_bot_" + bot + ".tpl";
   int h = FileOpen(fname, FILE_WRITE | FILE_TXT | FILE_UNICODE);
   if(h == INVALID_HANDLE)
     {
      msg = "template file write failed (error " + IntegerToString(GetLastError()) + ")";
      return false;
     }
   FileWriteString(h, tpl);
   FileClose(h);
   long id = ChartOpen(sym, tf);
   if(id == 0)
     {
      msg = "ChartOpen failed (error " + IntegerToString(GetLastError()) + ")";
      return false;
     }
   ResetLastError();
   if(!ChartApplyTemplate(id, "\\Files\\" + fname))
     {
      int err = GetLastError();
      ChartClose(id);
      msg = "ChartApplyTemplate failed (error " + IntegerToString(err) + ")";
      return false;
     }
   ArrayResize(g_verBots, g_verCount + 1, 4);
   ArrayResize(g_verIds, g_verCount + 1, 4);
   ArrayResize(g_verExperts, g_verCount + 1, 4);
   ArrayResize(g_verDeadline, g_verCount + 1, 4);
   g_verBots[g_verCount] = bot;
   g_verIds[g_verCount] = id;
   g_verExperts[g_verCount] = expert;
   g_verDeadline[g_verCount] = TimeLocal() + VERIFY_TIMEOUT_SEC;
   g_verCount++;
   SaveVerifications();
   if(existing >= 0)
      RemoveChartAt(existing);
   ArrayResize(g_chartBots, g_chartCount + 1, 8);
   ArrayResize(g_chartIds, g_chartCount + 1, 8);
   g_chartBots[g_chartCount] = bot;
   g_chartIds[g_chartCount] = id;
   g_chartCount++;
   SaveChartMap();
   PrintFormat("cmd %I64d: bot %s attached on chart %I64d (%s %s, magic %I64d); check the Experts log for its init",
               cmdId, bot, id, sym, tfs, magic);
   extra = "{\"type\":\"ea_attached\",\"cmd_id\":" + JsonInt(cmdId) + ",\"bot\":" + JsonStr(bot) +
           ",\"chart_id\":" + JsonStr(IntegerToString(id)) + ",\"symbol\":" + JsonStr(sym) +
           ",\"timeframe\":" + JsonStr(tfs) + ",\"magic\":" + JsonInt(magic) + "}";
   msg = "";
   return true;
  }

bool ExecDetach(CJsonDoc &doc, const int cmd, const long cmdId, string &msg, string &extra)
  {
   string bot = "", cid = "";
   doc.GetString(cmd, "bot", bot);
   doc.GetString(cmd, "chart_id", cid);
   long given = (cid != "") ? StringToInteger(cid) : 0;
   int idx = ChartIndexByBot(bot);
   long mapped = (idx >= 0) ? g_chartIds[idx] : 0;
   if(given == ChartID() || mapped == ChartID())
     {
      msg = "refusing to close the bridge EA's own chart";
      return false;
     }
//--- yalnız bu EA'nın açtığı (eşlemedeki) grafikler: kullanıcı grafikleri ve başka EA'lar kapatılamaz
   if(given != 0 && !IsMappedChart(given))
     {
      msg = "chart " + cid + " was not opened by this EA; refused";
      return false;
     }
   RemoveVerFor(bot, given);
//--- verilen grafik VE botun eşlemedeki grafiği (farklı olabilirler) kapatılır; eşleme yalnız grafik gerçekten
//--- kapandıysa / yoksa silinir, böylece kapanmayan grafik izlenmeye devam eder
   bool closedAny = false, failed = false;
   if(given != 0 && ChartExists(given))
     {
      if(ChartClose(given))
         closedAny = true;
      else
         failed = true;
     }
   if(mapped != 0 && mapped != given && ChartExists(mapped))
     {
      if(ChartClose(mapped))
         closedAny = true;
      else
         failed = true;
     }
   if(idx >= 0 && (mapped == 0 || !ChartExists(mapped) || mapped == given))
      if(!failed)
         RemoveChartAt(idx);
   extra = "{\"type\":\"ea_detached\",\"cmd_id\":" + JsonInt(cmdId) + ",\"bot\":" + JsonStr(bot) +
           ",\"chart_id\":" + JsonStr(IntegerToString(given != 0 ? given : mapped)) + ",\"closed\":" + JsonBool(closedAny) + "}";
   if(failed)
     {
      msg = "ChartClose failed (error " + IntegerToString(GetLastError()) + ")";
      return false;
     }
   msg = closedAny ? "" : "chart already closed";
   return true;
  }

//--- ATTACH_EA sonrası: grafikte gerçekten EA çalışıyor mu (CHART_EXPERT_NAME); süre dolarsa grafik kapatılır
void CheckAttachVerifications()
  {
   int i = 0;
   while(i < g_verCount)
     {
      long id = g_verIds[i];
      string verdict = "";
      if(!ChartExists(id))
         verdict = "{\"type\":\"ea_attach_failed\",\"bot\":" + JsonStr(g_verBots[i]) + ",\"chart_id\":" +
                   JsonStr(IntegerToString(id)) + ",\"reason\":\"chart closed\"}";
      else
        {
         string name = ChartGetString(id, CHART_EXPERT_NAME);
         if(name != "" && g_verExperts[i] != "" && name == g_verExperts[i])
            verdict = "{\"type\":\"ea_verified\",\"bot\":" + JsonStr(g_verBots[i]) + ",\"chart_id\":" +
                      JsonStr(IntegerToString(id)) + ",\"expert\":" + JsonStr(name) + "}";
         else
            if(TimeLocal() > g_verDeadline[i])
              {
               ChartClose(id);
               int idx = ChartIndexByBot(g_verBots[i]);
               if(idx >= 0 && g_chartIds[idx] == id)
                  RemoveChartAt(idx);
               verdict = "{\"type\":\"ea_attach_failed\",\"bot\":" + JsonStr(g_verBots[i]) + ",\"chart_id\":" +
                         JsonStr(IntegerToString(id)) + ",\"reason\":" +
                         JsonStr("expert '" + g_verExperts[i] + "' not loaded (chart expert: '" + name + "')") + "}";
               PrintFormat("bot %s: expert not loaded on chart %I64d within %d s; chart closed", g_verBots[i], id, VERIFY_TIMEOUT_SEC);
              }
        }
      if(verdict == "")
        {
         i++;
         continue;
        }
      PushEvent(verdict);
      RemoveVerAt(i);
     }
  }

bool ExecGetBars(CJsonDoc &doc, const int cmd, const long cmdId, string &msg, string &extra)
  {
   string sym = "", tfs = "";
   long count = 0;
   if(!doc.GetString(cmd, "symbol", sym) || !doc.GetString(cmd, "timeframe", tfs) || !doc.GetLong(cmd, "count", count))
     {
      msg = "missing symbol, timeframe or count";
      return false;
     }
   if(count < 1 || count > 500)
     {
      msg = "count must be 1..500";
      return false;
     }
   bool tfOk = false;
   ENUM_TIMEFRAMES tf = TfFromString(tfs, tfOk);
   if(!tfOk || !SymbolSelect(sym, true))
     {
      msg = "invalid timeframe or symbol";
      return false;
     }
   MqlRates rates[];
   ArraySetAsSeries(rates, false);   // eskiden yeniye
   int got = CopyRates(sym, tf, 0, (int)count, rates);
   if(got <= 0)
     {
      msg = "CopyRates failed (error " + IntegerToString(GetLastError()) + "); history may still be loading";
      return false;
     }
   int d = SymDigits(sym);
   string j = "[";
   for(int i = 0; i < got; i++)
     {
      if(i > 0)
         j += ",";
      j += "[" + JsonInt(ServerToUtc(rates[i].time)) + "," + JsonNum(rates[i].open, d) + "," + JsonNum(rates[i].high, d) +
           "," + JsonNum(rates[i].low, d) + "," + JsonNum(rates[i].close, d) + "," + JsonInt((long)rates[i].tick_volume) + "]";
     }
   j += "]";
   extra = "{\"type\":\"bars\",\"cmd_id\":" + JsonInt(cmdId) + ",\"symbol\":" + JsonStr(sym) +
           ",\"timeframe\":" + JsonStr(tfs) + ",\"bars\":" + j + "}";
   msg = "";
   return true;
  }

//+------------------------------------------------------------------+
//| Yanıt işleme                                                     |
//+------------------------------------------------------------------+
void ExecuteCommand(CJsonDoc &doc, const int cmd)
  {
   long cmdId = 0;
   string type = "";
   doc.GetLong(cmd, "cmd_id", cmdId);
   doc.GetString(cmd, "type", type);
//--- daha önce işlenmiş komut: tekrar uygulama, kayıtlı sonucu yeniden ack et
   int idx = FindCmd(cmdId);
   if(idx >= 0)
     {
      int st = g_cmdStatus[idx];
      string m = (st == CMD_PENDING) ? "duplicate cmd_id: previous execution was interrupted, check positions"
                 : "duplicate cmd_id: already processed";
      PushEvent(EvAck(cmdId, st == CMD_OK, m));
      PrintFormat("cmd %I64d %s ignored: %s", cmdId, type, m);
      return;
     }
//--- önce "uygulanıyor" olarak kaydet: çökme olursa tekrar uygulanmaz
   RecordCmd(cmdId, CMD_PENDING);
   bool ok = false;
   string msg = "";
   string extra = "";
   long expires = 0;
   bool hasExpiry = doc.GetLong(cmd, "expires_at", expires);
   string why = "";
//--- salt okunur / riski azaltan komutlar her modda çalışır (bar verisi, grafik listesi, bot durdurma)
   bool control = (type == "GET_BARS" || type == "LIST_CHARTS" || type == "DETACH_EA");
//--- süresiz komut REDDEDİLİR: MAX_CMD_HISTORY'den eski bir cmd_id'nin yeniden oynatılmasını expires_at durdurur
   if(!hasExpiry || expires <= 0)
      msg = "command without expires_at refused";
   else
   if(!control && !ModeAllows(why))
      msg = why;
   else
      if((long)TimeGMT() > expires + EXPIRY_SKEW_SEC)
         msg = "command expired";
      else
         if(type == "GET_BARS")
            ok = ExecGetBars(doc, cmd, cmdId, msg, extra);
         else
         if(type == "LIST_CHARTS")
            ok = ExecListCharts(cmdId, msg, extra);
         else
         if(type == "DETACH_EA")
            ok = ExecDetach(doc, cmd, cmdId, msg, extra);
         else
         if(type == "ATTACH_EA")
            ok = ExecAttach(doc, cmd, cmdId, msg, extra);
         else
         if(type == "OPEN")
            ok = ExecOpen(doc, cmd, cmdId, msg, extra);
         else
            if(type == "CLOSE")
               ok = ExecClose(doc, cmd, false, msg);
            else
               if(type == "CLOSE_PARTIAL")
                  ok = ExecClose(doc, cmd, true, msg);
               else
                  if(type == "CLOSE_ALL")
                     ok = ExecCloseAll(doc, cmd, msg);
                  else
                     if(type == "MODIFY")
                        ok = ExecModify(doc, cmd, msg);
                     else
                        if(type == "CANCEL_PENDING")
                           ok = ExecCancel(doc, cmd, msg);
                        else
                           if(type == "BREAKEVEN")
                              ok = ExecBreakeven(doc, cmd, msg);
                           else
                              msg = "unknown command type: " + type;
   g_trade.SetExpertMagicNumber((ulong)MagicNumber);
//--- sonuç olayı (opened/placed/bars/...) ack'ten ÖNCE kuyruğa (dosyaya) yazılır: arada çökme olursa sonuç kaybolmaz;
//--- komut CMD_PENDING kalır ve tekrar gelirse "interrupted, check positions" ile ack edilir
   if(extra != "")
      PushEvent(extra);
   RecordCmd(cmdId, ok ? CMD_OK : CMD_FAILED);
   PushEvent(EvAck(cmdId, ok, msg));
   PrintFormat("cmd %I64d %s -> %s %s", cmdId, type, ok ? "OK" : "FAILED", msg);
  }

//--- sunucudaki gerçek yazım (XAUUSDm): büyük/küçük harfe duyarsız arama; değişmeyen liste için önbellek
string g_canonKeys[];
string g_canonVals[];
string CanonicalSymbol(const string s)
  {
   for(int k = 0; k < ArraySize(g_canonKeys); k++)
      if(g_canonKeys[k] == s)
         return g_canonVals[k];
   string found = s;
   int total = SymbolsTotal(false);
   for(int i = 0; i < total; i++)
     {
      string n = SymbolName(i, false);
      if(n == s)
        {
         found = n;
         break;
        }
      if(StringCompare(n, s, false) == 0)
         found = n;
     }
   int sz = ArraySize(g_canonKeys);
   if(sz < 200)
     {
      ArrayResize(g_canonKeys, sz + 1);
      ArrayResize(g_canonVals, sz + 1);
      g_canonKeys[sz] = s;
      g_canonVals[sz] = found;
     }
   return found;
  }

void HandleResponse(const string body)
  {
   CJsonDoc doc;
   if(!doc.Parse(body))
     {
      PrintFormat("response parse error (%s); nothing executed. body: %s", doc.Error(), SubStr(body, 0, 300));
      return;
     }
   int root = 0;
   if(doc.Type(root) != JT_OBJ)
     {
      Print("response is not a JSON object; nothing executed");
      return;
     }
//--- mod: komutlar yalnız ModeAllows() izin verirse uygulanır (bilinmeyen/eksik mod = ret)
   string mode = "";
   bool liveAck = false;
   if(!doc.GetString(root, "mode", mode))
      mode = "";
   if(!doc.GetBool(root, "live_ack", liveAck))
      liveAck = false;
   g_mode = mode;
   g_liveAck = liveAck;
   if(mode != g_lastMode)
     {
      PrintFormat("core mode: %s%s (account: %s)", mode, liveAck ? " + live_ack" : "", AccountTradeModeName());
      g_lastMode = mode;
     }
   CheckBotPolicy();
//--- izlenecek semboller (fiyatları bir sonraki istekte raporlanır)
   int w = doc.Find(root, "watch");
   if(doc.Type(w) == JT_ARR)
     {
      int nw = doc.Size(w);
      if(nw > MAX_WATCH)
         nw = MAX_WATCH;
      ArrayResize(g_watch, 0);
      g_watchCount = 0;
      for(int i = 0; i < nw; i++)
        {
         string s = "";
         if(!doc.NodeString(doc.At(w, i), s) || s == "" || StringLen(s) > 32)
            continue;
         s = CanonicalSymbol(s);
         ArrayResize(g_watch, g_watchCount + 1, 8);
         g_watch[g_watchCount] = s;
         g_watchCount++;
        }
     }
//--- yönetilecek bot/strateji magic'leri (yoksa liste boşalır: yalnız köprü magic'i)
   int bm = doc.Find(root, "bot_magics");
   ArrayResize(g_botMagics, 0);
   g_botMagicCount = 0;
   if(doc.Type(bm) == JT_ARR)
      for(int i = 0; i < doc.Size(bm) && i < 100; i++)
        {
         long m = 0;
         if(!doc.NodeLong(doc.At(bm, i), m) || m <= 0 || m == MagicNumber)
            continue;
         ArrayResize(g_botMagics, g_botMagicCount + 1, 8);
         g_botMagics[g_botMagicCount] = m;
         g_botMagicCount++;
        }
   int cmds = doc.Find(root, "commands");
   if(cmds < 0 || doc.Type(cmds) == JT_NULL)
      return;
   if(doc.Type(cmds) != JT_ARR)
     {
      Print("'commands' is not an array; nothing executed");
      return;
     }
   int n = doc.Size(cmds);
   if(n == 0)
      return;
   if(n > MAX_COMMANDS)
     {
      PrintFormat("too many commands in one response (%d); nothing executed", n);
      return;
     }
//--- önce tüm komutların iskeletini doğrula; biri bozuksa hiçbiri uygulanmaz
   for(int i = 0; i < n; i++)
     {
      int c = doc.At(cmds, i);
      long id = 0;
      string type = "";
      if(doc.Type(c) != JT_OBJ || !doc.GetLong(c, "cmd_id", id) || id <= 0 || !doc.GetString(c, "type", type))
        {
         PrintFormat("malformed command at index %d; nothing executed", i);
         return;
        }
     }
   for(int i = 0; i < n && !IsStopped(); i++)
      ExecuteCommand(doc, doc.At(cmds, i));
  }

//+------------------------------------------------------------------+
//| İstek gövdesi                                                    |
//+------------------------------------------------------------------+
string BuildAccount()
  {
   string why = "";
   bool allowed = TradeAllowed(why);
   string j = "{";
   j += "\"login\":" + JsonInt(AccountInfoInteger(ACCOUNT_LOGIN));
   j += ",\"server\":" + JsonStr(AccountInfoString(ACCOUNT_SERVER));
   j += ",\"currency\":" + JsonStr(AccountInfoString(ACCOUNT_CURRENCY));
   j += ",\"balance\":" + JsonNum(AccountInfoDouble(ACCOUNT_BALANCE), 2);
   j += ",\"equity\":" + JsonNum(AccountInfoDouble(ACCOUNT_EQUITY), 2);
   j += ",\"margin\":" + JsonNum(AccountInfoDouble(ACCOUNT_MARGIN), 2);
   j += ",\"margin_free\":" + JsonNum(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2);
   j += ",\"leverage\":" + JsonInt(AccountInfoInteger(ACCOUNT_LEVERAGE));
   j += ",\"trade_mode\":" + JsonStr(AccountTradeModeName());
   j += ",\"margin_mode\":" + JsonStr(IsHedging() ? "hedging" : "netting");
   j += ",\"trade_allowed\":" + JsonBool(allowed);
   j += ",\"terminal_trade_allowed\":" + JsonBool(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) != 0);
   j += ",\"trade_block_reason\":" + JsonStr(why);
   j += "}";
   return j;
  }

string BuildQuote(const string sym)
  {
   MqlTick t;
   if(!SymbolInfoTick(sym, t) || t.bid <= 0.0 || t.ask <= 0.0)
      return "";
   int d = SymDigits(sym);
   string j = "{";
   j += "\"symbol\":" + JsonStr(sym);
   j += ",\"bid\":" + JsonNum(t.bid, d);
   j += ",\"ask\":" + JsonNum(t.ask, d);
   j += ",\"time\":" + JsonInt(ServerToUtc(t.time));
   j += ",\"digits\":" + JsonInt(d);
   j += ",\"point\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_POINT), 10);
   j += ",\"tick_size\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE), 10);
   j += ",\"tick_value\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE), 10);
   j += ",\"tick_value_loss\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE_LOSS), 10);
   j += ",\"contract_size\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE), 4);
   j += ",\"volume_min\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN), 8);
   j += ",\"volume_step\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP), 8);
   j += ",\"volume_max\":" + JsonNum(SymbolInfoDouble(sym, SYMBOL_VOLUME_MAX), 8);
   j += ",\"stops_level\":" + JsonInt(SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL));
   j += ",\"trade_mode\":" + JsonStr(TradeModeName(SymbolInfoInteger(sym, SYMBOL_TRADE_MODE)));
   j += "}";
   return j;
  }

//--- grafik sembolü + çekirdeğin istediği semboller (Market Watch'a eklenir ki tick gelsin)
string BuildQuotes()
  {
   string done[];
   int nd = 0;
   string j = "[";
   int written = 0;
   for(int i = -1; i < g_watchCount; i++)
     {
      string sym = (i < 0) ? _Symbol : g_watch[i];
      bool dup = false;
      for(int k = 0; k < nd; k++)
         if(done[k] == sym)
            dup = true;
      if(dup)
         continue;
      ArrayResize(done, nd + 1, 8);
      done[nd] = sym;
      nd++;
      if(!SymbolSelect(sym, true))
         continue;
      string q = BuildQuote(sym);
      if(q == "")
         continue;
      if(written > 0)
         j += ",";
      j += q;
      written++;
     }
   j += "]";
   return j;
  }

string BuildPositions()
  {
   ulong tickets[];
   int n = CollectMagicPositions(tickets, "", -1);
   string j = "[";
   int written = 0;
   for(int i = 0; i < n; i++)
     {
      if(!PositionSelectByTicket(tickets[i]))
         continue;
      string sym = PositionGetString(POSITION_SYMBOL);
      int d = SymDigits(sym);
      long ptype = PositionGetInteger(POSITION_TYPE);
      if(written > 0)
         j += ",";
      j += "{";
      j += "\"ticket\":" + JsonInt((long)tickets[i]);
      j += ",\"symbol\":" + JsonStr(sym);
      j += ",\"type\":" + JsonStr(ptype == POSITION_TYPE_BUY ? "buy" : "sell");
      j += ",\"volume\":" + JsonNum(PositionGetDouble(POSITION_VOLUME), VolDigitsS(sym));
      j += ",\"price_open\":" + JsonNum(PositionGetDouble(POSITION_PRICE_OPEN), d);
      j += ",\"price_current\":" + JsonNum(PositionGetDouble(POSITION_PRICE_CURRENT), d);
      j += ",\"sl\":" + JsonNum(PositionGetDouble(POSITION_SL), d);
      j += ",\"tp\":" + JsonNum(PositionGetDouble(POSITION_TP), d);
      j += ",\"profit\":" + JsonNum(PositionGetDouble(POSITION_PROFIT), 2);
      j += ",\"swap\":" + JsonNum(PositionGetDouble(POSITION_SWAP), 2);
      j += ",\"magic\":" + JsonInt(PositionGetInteger(POSITION_MAGIC));
      j += ",\"comment\":" + JsonStr(PositionGetString(POSITION_COMMENT));
      j += ",\"time\":" + JsonInt(ServerToUtc((datetime)PositionGetInteger(POSITION_TIME)));
      j += "}";
      written++;
     }
   j += "]";
   return j;
  }

string BuildOrders()
  {
   string j = "[";
   int written = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong t = OrderGetTicket(i);
      if(t == 0)
         continue;
      if(!IsOurMagic(OrderGetInteger(ORDER_MAGIC)))
         continue;
      long otype = OrderGetInteger(ORDER_TYPE);
      if(!IsPendingType(otype))
         continue;
      string sym = OrderGetString(ORDER_SYMBOL);
      int d = SymDigits(sym);
      if(written > 0)
         j += ",";
      j += "{";
      j += "\"ticket\":" + JsonInt((long)t);
      j += ",\"symbol\":" + JsonStr(sym);
      j += ",\"type\":" + JsonStr(OrderTypeName(otype));
      j += ",\"volume\":" + JsonNum(OrderGetDouble(ORDER_VOLUME_CURRENT), VolDigitsS(sym));
      j += ",\"price\":" + JsonNum(OrderGetDouble(ORDER_PRICE_OPEN), d);
      j += ",\"sl\":" + JsonNum(OrderGetDouble(ORDER_SL), d);
      j += ",\"tp\":" + JsonNum(OrderGetDouble(ORDER_TP), d);
      j += ",\"magic\":" + JsonInt(OrderGetInteger(ORDER_MAGIC));
      j += ",\"comment\":" + JsonStr(OrderGetString(ORDER_COMMENT));
      j += ",\"time\":" + JsonInt(ServerToUtc((datetime)OrderGetInteger(ORDER_TIME_SETUP)));
      j += "}";
      written++;
     }
   j += "]";
   return j;
  }

string BuildRequest(int &sentEvents, long &droppedReported)
  {
   droppedReported = g_eventsDropped;
   sentEvents = (g_eventCount < MAX_EVENTS_PER_SYNC) ? g_eventCount : MAX_EVENTS_PER_SYNC;
   string j = "{";
   j += "\"protocol\":" + IntegerToString(PROTOCOL_VERSION);
   j += ",\"ea_version\":" + JsonStr(EA_VERSION);
   j += ",\"magic\":" + JsonInt(MagicNumber);
   j += ",\"events_dropped\":" + JsonInt(g_eventsDropped);
   j += ",\"account\":" + BuildAccount();
   j += ",\"quotes\":" + BuildQuotes();
   j += ",\"positions\":" + BuildPositions();
   j += ",\"orders\":" + BuildOrders();
   j += ",\"charts\":" + BuildCharts();
   j += ",\"events\":[";
   for(int i = 0; i < sentEvents; i++)
     {
      if(i > 0)
         j += ",";
      j += g_events[i];
     }
   j += "]}";
   return j;
  }

//+------------------------------------------------------------------+
//| HTTP                                                             |
//+------------------------------------------------------------------+
string BytesToString(const char &bytes[])
  {
   int n = ArraySize(bytes);
   if(n <= 0)
      return "";
   uchar tmp[];
   ArrayResize(tmp, n);
   for(int i = 0; i < n; i++)
      tmp[i] = (uchar)bytes[i];
   return CharArrayToString(tmp, 0, n, CP_UTF8);
  }

string WebErrorText(const int code)
  {
   if(code == 4014)
      return "4014 WebRequest is not allowed for this URL: add the core URL in Tools > Options > Expert Advisors > 'Allow WebRequest for listed URL'";
   if(code == 5200)
      return "5200 invalid URL";
   if(code == 5201)
      return "5201 could not connect to the core";
   if(code == 5202)
      return "5202 request timed out";
   if(code == 5203)
      return "5203 HTTP request failed";
   return "error " + IntegerToString(code);
  }

void HttpFail(const string what)
  {
   g_httpFailStreak++;
   ulong now = GetTickCount64();
   if(g_httpFailStreak == 1 || now - g_lastHttpLogMs >= LOG_THROTTLE_MS)
     {
      PrintFormat("sync failed (%d in a row, %d event(s) queued): %s", g_httpFailStreak, g_eventCount, what);
      g_lastHttpLogMs = now;
     }
  }

bool DllsAllowed()
  {
   return MQLInfoInteger(MQL_DLLS_ALLOWED) != 0 && TerminalInfoInteger(TERMINAL_DLLS_ALLOWED) != 0;
  }

//--- "http(s)://host[:port]/path" -> parçalar
bool ParseUrl(const string url, bool &secure, string &host, int &port, string &path)
  {
   string rest = "";
   if(StringFind(url, "https://") == 0)
     {
      secure = true;
      rest = StringSubstr(url, 8);
      port = 443;
     }
   else
      if(StringFind(url, "http://") == 0)
        {
         secure = false;
         rest = StringSubstr(url, 7);
         port = 80;
        }
      else
         return false;
   int slash = StringFind(rest, "/");
   string hostport = (slash < 0) ? rest : StringSubstr(rest, 0, slash);
   path = (slash < 0) ? "/" : StringSubstr(rest, slash);
   int colon = StringFind(hostport, ":");
   if(colon >= 0)
     {
      host = StringSubstr(hostport, 0, colon);
      port = (int)StringToInteger(StringSubstr(hostport, colon + 1));
     }
   else
      host = hostport;
   return StringLen(host) > 0 && port > 0;
  }

//--- WinINet ile POST; dönüş HTTP durum kodu, hata durumunda -1 (why doldurulur)
int WinInetPost(const string headers, uchar &data[], const int len, char &result[], string &why)
  {
   bool secure = false;
   string host = "", path = "";
   int port = 0;
   if(!ParseUrl(CoreUrl, secure, host, port, path))
     {
      why = "invalid CoreUrl";
      return -1;
     }
   if(g_hInet == 0)
     {
      g_hInet = InternetOpenW("KomutaBridgeEA/" + EA_VERSION, 1, NULL, NULL, 0);   // INTERNET_OPEN_TYPE_DIRECT
      if(g_hInet == 0)
        {
         why = "InternetOpen failed";
         return -1;
        }
      int ms = g_httpTimeout;
      InternetSetOptionW(g_hInet, 2, ms, 4);   // CONNECT_TIMEOUT
      InternetSetOptionW(g_hInet, 5, ms, 4);   // SEND_TIMEOUT
      InternetSetOptionW(g_hInet, 6, ms, 4);   // RECEIVE_TIMEOUT
     }
   long hConn = InternetConnectW(g_hInet, host, port, NULL, NULL, 3, 0, 0);   // INTERNET_SERVICE_HTTP
   if(hConn == 0)
     {
      why = "5201 could not connect to the core (WinINet)";
      return -1;
     }
   // RELOAD | NO_CACHE_WRITE | NO_COOKIES (+ SECURE)
   int flags = (int)(0x80000000 | 0x04000000 | 0x00080000);
   if(secure)
      flags |= 0x00800000;
   long hReq = HttpOpenRequestW(hConn, "POST", path, "HTTP/1.1", NULL, 0, flags, 0);
   if(hReq == 0)
     {
      InternetCloseHandle(hConn);
      why = "HttpOpenRequest failed";
      return -1;
     }
   int status = -1;
   if(HttpSendRequestW(hReq, headers, StringLen(headers), data, len) == 0)
      why = "5203 HTTP request failed (WinINet)";
   else
     {
      int code = 0, codeLen = 4, idx = 0;
      if(HttpQueryInfoW(hReq, 19 | 0x20000000, code, codeLen, idx) != 0)   // STATUS_CODE | FLAG_NUMBER
         status = code;
      else
         why = "no HTTP status (WinINet)";
      uchar buf[];
      ArrayResize(buf, 8192);
      ArrayResize(result, 0);
      int got = 0;
      while(InternetReadFile(hReq, buf, 8192, got) != 0 && got > 0)
        {
         int old = ArraySize(result);
         if(old + got > JSON_MAX_LEN)
            break;
         ArrayResize(result, old + got);
         for(int i = 0; i < got; i++)
            result[old + i] = (char)buf[i];
         got = 0;
        }
     }
   InternetCloseHandle(hReq);
   InternetCloseHandle(hConn);
   return status;
  }


void Sync()
  {
   if(g_isTester)
      return;
   int sent = 0;
   long droppedReported = 0;
   string body = BuildRequest(sent, droppedReported);
//--- UTF-8 bayt dizisi (sondaki 0 hariç)
   uchar raw[];
   int n = StringToCharArray(body, raw, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0 && raw[n - 1] == 0)
      n--;
   if(n < 0)
      n = 0;
   char data[];
   ArrayResize(data, n);
   for(int i = 0; i < n; i++)
      data[i] = (char)raw[i];
   char result[];
   string respHeaders = "";
   string headers = "Content-Type: application/json\r\nX-EA-Token: " + g_token + "\r\n";
   int status = -1;
   if(HttpMode == 2 || (HttpMode == 0 && g_useWinInet))
     {
      if(!DllsAllowed())
        {
         HttpFail("WinINet needs 'Allow DLL imports' (Tools > Options > Expert Advisors and the EA's own settings)");
         return;
        }
      uchar raw2[];
      ArrayResize(raw2, n);
      for(int i = 0; i < n; i++)
         raw2[i] = (uchar)data[i];
      string why = "";
      status = WinInetPost(headers, raw2, n, result, why);
      if(status == -1)
        {
         HttpFail(why);
         return;
        }
     }
   else
     {
      ResetLastError();
      status = WebRequest("POST", CoreUrl, headers, g_httpTimeout, data, result, respHeaders);
      if(status == -1)
        {
         int err = GetLastError();
         if(err == 4014 && HttpMode == 0 && DllsAllowed())
           {
            g_useWinInet = true;
            Print("WebRequest is not allowed for the core URL; switching to WinINet");
            return;
           }
         HttpFail(WebErrorText(err) + (err == 4014 && HttpMode == 0 ? " (or allow DLL imports for the WinINet fallback)" : ""));
         return;
        }
     }
   string resp = BytesToString(result);
   if(status != 200)
     {
      string hint = (status == 401) ? " (EA token does not match the core EA_TOKEN; check " + TOKEN_FILE + ")" : "";
      HttpFail("HTTP " + IntegerToString(status) + hint + ": " + SubStr(resp, 0, 200));
      return;
     }
   if(g_httpFailStreak > 0)
      PrintFormat("sync recovered after %d failure(s)", g_httpFailStreak);
   g_httpFailStreak = 0;
//--- core olayları aldı: gönderilenleri kuyruktan çıkar
   if(sent > 0)
     {
      DropEvents(sent);
      SaveEvents();
     }
//--- çekirdek düşen olay sayısını aldı: yalnız bildirilen kadarını düş (bu arada yenileri düşmüş olabilir)
   g_eventsDropped -= droppedReported;
   if(g_eventsDropped < 0)
      g_eventsDropped = 0;
   HandleResponse(resp);
  }

//+------------------------------------------------------------------+
//| Anlaşma olayları: kapanış ve bekleyen emir gerçekleşmesi         |
//+------------------------------------------------------------------+
string DealReasonName(const long reason)
  {
   if(reason == DEAL_REASON_TP)
      return "tp";
   if(reason == DEAL_REASON_SL)
      return "sl";
   if(reason == DEAL_REASON_CLIENT || reason == DEAL_REASON_MOBILE || reason == DEAL_REASON_WEB)
      return "manual";
   if(reason == DEAL_REASON_EXPERT)
      return "command";
   if(reason == DEAL_REASON_SO)
      return "stopout";
   return "unknown";
  }

//--- pozisyonun açılış anlaşmasının magic'i (geçmişten); bulunamazsa -1
long OpeningMagic(const ulong positionId)
  {
   if(positionId == 0 || !HistorySelectByPosition((long)positionId))
      return -1;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0)
         continue;
      if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_IN)
         continue;
      return HistoryDealGetInteger(d, DEAL_MAGIC);
     }
   return -1;
  }

//--- pozisyonun açılış anlaşması bizim magic'imizle mi açıldı
bool OpenedByUs(const ulong positionId)
  {
   long m = OpeningMagic(positionId);
   return (m > 0 && IsOurMagic(m));
  }

//--- 1: işlendi (olay üretildi ya da bizimle ilgisiz), 0: henüz okunamadı
int TryResolveDeal(const ulong deal)
  {
   if(!HistoryDealSelect(deal))
      return 0;
//--- önce tüm alanları oku (sahiplik kontrolü geçmiş seçimini değiştirir)
   string sym     = HistoryDealGetString(deal, DEAL_SYMBOL);
   long   entry   = HistoryDealGetInteger(deal, DEAL_ENTRY);
   long   dtype   = HistoryDealGetInteger(deal, DEAL_TYPE);
   ulong  posId   = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   ulong  orderId = (ulong)HistoryDealGetInteger(deal, DEAL_ORDER);
   long   magic   = HistoryDealGetInteger(deal, DEAL_MAGIC);
   long   reason  = HistoryDealGetInteger(deal, DEAL_REASON);
   double price   = HistoryDealGetDouble(deal, DEAL_PRICE);
   double profit  = HistoryDealGetDouble(deal, DEAL_PROFIT);
   double swap    = HistoryDealGetDouble(deal, DEAL_SWAP);
   double comm    = HistoryDealGetDouble(deal, DEAL_COMMISSION);
   double volume  = HistoryDealGetDouble(deal, DEAL_VOLUME);
   if(dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL)
      return 1;
   int d = SymDigits(sym);
//--- giriş: bekleyen emrimiz gerçekleştiyse pending_filled
   if(entry == DEAL_ENTRY_IN)
     {
      if(!IsOurMagic(magic))
         return 1;
      AddKnownTicket(posId);
      if(orderId == 0 || !HistoryOrderSelect(orderId))
         return 1;
      long otype = HistoryOrderGetInteger(orderId, ORDER_TYPE);
      if(!IsPendingType(otype))
         return 1;
      string ev = "{\"type\":\"pending_filled\",\"order\":" + JsonInt((long)orderId) +
                  ",\"ticket\":" + JsonInt((long)posId) + ",\"deal\":" + JsonInt((long)deal) +
                  ",\"symbol\":" + JsonStr(sym) + ",\"side\":" + JsonStr(dtype == DEAL_TYPE_BUY ? "buy" : "sell") +
                  ",\"volume\":" + JsonNum(volume, VolDigitsS(sym)) + ",\"price\":" + JsonNum(price, d) +
                  ",\"magic\":" + JsonInt(magic) + "}";
      PushEvent(ev);
      PrintFormat("pending order #%I64u filled: position #%I64u %s @ %s", orderId, posId, sym, PxS(sym, price));
      return 1;
     }
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY && entry != DEAL_ENTRY_INOUT)
      return 1;
//--- açılış magic'i: kapanış anlaşmasının magic'i farklı olabilir (eski sürüm köprü magic'iyle kapatırdı, elle kapatma 0)
   long openMagic = OpeningMagic(posId);
   bool ours = IsOurMagic(magic) || IsKnownTicket(posId) || (openMagic > 0 && IsOurMagic(openMagic));
   if(!ours)
      return 1;
   string reasonName = DealReasonName(reason);
   string ev = "{\"type\":\"closed\",\"ticket\":" + JsonInt((long)posId) +
               ",\"deal\":" + JsonInt((long)deal) +
               ",\"symbol\":" + JsonStr(sym) +
               ",\"price\":" + JsonNum(price, d) +
               ",\"profit\":" + JsonNum(profit, 2) +
               ",\"swap\":" + JsonNum(swap, 2) +
               ",\"commission\":" + JsonNum(comm, 2) +
               ",\"reason\":" + JsonStr(reasonName) +
               ",\"magic\":" + JsonInt(magic) +
               (openMagic > 0 ? ",\"position_magic\":" + JsonInt(openMagic) : "") +
               ",\"volume\":" + JsonNum(volume, VolDigitsS(sym)) + "}";
   PushEvent(ev);
   PrintFormat("closed #%I64u %s %s @ %s profit=%s reason=%s", posId, sym, DoubleToString(volume, VolDigitsS(sym)),
               PxS(sym, price), DoubleToString(profit, 2), reasonName);
   return 1;
  }

void QueueDeal(const ulong deal)
  {
   if(deal == 0)
      return;
   for(int i = 0; i < g_pendingCount; i++)
      if(g_pending[i].deal == deal)
         return;
   if(g_pendingCount >= MAX_PENDING_DEALS)
     {
      PrintFormat("pending deal list full, dropping deal %I64u", g_pending[0].deal);
      for(int i = 1; i < g_pendingCount; i++)
         g_pending[i - 1] = g_pending[i];
      g_pendingCount--;
     }
   ArrayResize(g_pending, g_pendingCount + 1, 16);
   g_pending[g_pendingCount].deal = deal;
   g_pending[g_pendingCount].attempts = 0;
   g_pendingCount++;
  }

void ProcessPendingDeals()
  {
   int i = 0;
   while(i < g_pendingCount)
     {
      int r = TryResolveDeal(g_pending[i].deal);
      g_pending[i].attempts++;
      if(r == 0 && g_pending[i].attempts < MAX_DEAL_ATTEMPTS)
        {
         i++;
         continue;
        }
      if(r == 0)
         PrintFormat("deal %I64u could not be read from history, giving up", g_pending[i].deal);
      for(int j = i + 1; j < g_pendingCount; j++)
         g_pending[j - 1] = g_pending[j];
      g_pendingCount--;
      ArrayResize(g_pending, g_pendingCount);
     }
  }

//+------------------------------------------------------------------+
//| EA token'ı: girdi boşsa konteynerin yazdığı dosyadan             |
//+------------------------------------------------------------------+
string ReadTokenFile(const int commonFlag)
  {
   if(!FileIsExist(TOKEN_FILE, commonFlag))
      return "";
   int h = FileOpen(TOKEN_FILE, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | commonFlag);
   if(h == INVALID_HANDLE)
      return "";
   string s = FileReadString(h);
   FileClose(h);
   StringTrimLeft(s);
   StringTrimRight(s);
   return s;
  }

bool TokenValid(const string tok)
  {
   if(StringLen(tok) == 0)
      return false;
   for(int i = 0; i < StringLen(tok); i++)
     {
      ushort c = StringGetCharacter(tok, i);
      if(c < 0x21 || c > 0x7E)
         return false;
     }
   return true;
  }

//+------------------------------------------------------------------+
//| Olay işleyicileri                                                |
//+------------------------------------------------------------------+
//--- aynı terminalde aynı magic ile ikinci bir kopya çalışmasın (komutlar iki kez uygulanırdı)
//--- Grafik kimliği (~1.3e17) double'ın 53 bitlik hassasiyetine SIĞMAZ; bu yüzden sahip kimliği iki
//--- 32 bitlik parça halinde iki ayrı global değişkende tutulur. Kilit bayrağı GlobalVariableSetOnCondition
//--- ile atomik alınır (0 -> 1). Hepsi geçici (GlobalVariableTemp): terminal kapanınca silinir.
string LockName()
  {
   return "kb_lock_" + IntegerToString(MagicNumber);
  }

void SplitId(const long id, double &hi, double &lo)
  {
   ulong u = (ulong)id;
   hi = (double)(u >> 32);
   lo = (double)(u & (ulong)0xFFFFFFFF);
  }

long JoinId(const double hi, const double lo)
  {
   ulong u = (((ulong)hi) << 32) | ((ulong)lo);
   return (long)u;
  }

long LockOwner()
  {
   string name = LockName();
   if(!GlobalVariableCheck(name + "_hi") || !GlobalVariableCheck(name + "_lo"))
      return 0;
   return JoinId(GlobalVariableGet(name + "_hi"), GlobalVariableGet(name + "_lo"));
  }

void WriteLockOwner(const long id)
  {
   string name = LockName();
   double hi = 0.0, lo = 0.0;
   SplitId(id, hi, lo);
   GlobalVariableTemp(name + "_hi");
   GlobalVariableTemp(name + "_lo");
   GlobalVariableSet(name + "_hi", hi);
   GlobalVariableSet(name + "_lo", lo);
  }

bool ChartAlive(const long id)
  {
   for(long c = ChartFirst(); c >= 0; c = ChartNext(c))
      if(c == id)
         return true;
   return false;
  }

bool TakeInstanceLock()
  {
   string name = LockName();
   long me = ChartID();
   if(!GlobalVariableCheck(name))
     {
      GlobalVariableTemp(name);
      GlobalVariableSet(name, 0.0);
     }
//--- atomik: yalnız bayrak 0 iken 1 yapan kazanır
   if(GlobalVariableSetOnCondition(name, 1.0, 0.0))
     {
      WriteLockOwner(me);
      return true;
     }
//--- bayrak 1 ama sahip 0: kazanan SetOnCondition ile WriteLockOwner arasında olabilir. Hemen devralma
//--- (iki kopya, çift OPEN); sahibin yazılmasını kısa süre bekle. Hâlâ 0 ise kazanan yazamadan öldü: devral.
   long owner = LockOwner();
   for(int w = 0; w < LOCK_OWNER_WAIT_STEPS && owner == 0; w++)
     {
      Sleep(LOCK_OWNER_WAIT_MS);
      owner = LockOwner();
     }
   if(owner == me)
      return true;
   if(owner != 0 && ChartAlive(owner))
      return false;
//--- sahibi olmayan / ölü grafiğe ait kilit: devral ve devraldığını doğrula
   WriteLockOwner(me);
   Sleep(50);
   return (LockOwner() == me);
  }

void ReleaseInstanceLock()
  {
   string name = LockName();
   if(LockOwner() != ChartID())
      return;
   GlobalVariableDel(name + "_hi");
   GlobalVariableDel(name + "_lo");
   GlobalVariableSet(name, 0.0);
  }

int OnInit()
  {
   g_isTester = (MQLInfoInteger(MQL_TESTER) != 0);
   if(!g_isTester && !TakeInstanceLock())
     {
      PrintFormat("another KomutaBridgeEA with magic %I64d is already running on chart %I64d; this copy stops",
                  MagicNumber, LockOwner());
      return INIT_FAILED;
     }
//--- girdiler
   if(StringFind(CoreUrl, "https://") != 0 && StringFind(CoreUrl, "http://") != 0)
     {
      Print("CoreUrl must start with https:// or http://");
      return INIT_PARAMETERS_INCORRECT;
     }
   g_token = EaToken;
   StringTrimLeft(g_token);
   StringTrimRight(g_token);
   if(g_token == "")
      g_token = ReadTokenFile(0);
   if(g_token == "")
      g_token = ReadTokenFile(FILE_COMMON);
   if(!TokenValid(g_token))
     {
      PrintFormat("EA token missing or invalid: set the EaToken input or write MQL5\\Files\\%s (the container does this from EA_TOKEN)", TOKEN_FILE);
      return INIT_PARAMETERS_INCORRECT;
     }
   if(MagicNumber <= 0)
     {
      Print("MagicNumber must be positive");
      return INIT_PARAMETERS_INCORRECT;
     }
   g_syncMs = (SyncIntervalMs < 200) ? 200 : ((SyncIntervalMs > 60000) ? 60000 : SyncIntervalMs);
   g_httpTimeout = (HttpTimeoutMs < 500) ? 500 : ((HttpTimeoutMs > 60000) ? 60000 : HttpTimeoutMs);
//--- kalıcı kayıt adları
   g_cmdFile   = "komuta_" + IntegerToString(MagicNumber) + "_cmds.txt";
   g_eventFile = "komuta_" + IntegerToString(MagicNumber) + "_events.txt";
   g_chartFile = "komuta_" + IntegerToString(MagicNumber) + "_charts.txt";
   g_verFile   = "komuta_" + IntegerToString(MagicNumber) + "_verify.txt";
//--- işlem nesnesi
   g_trade.SetExpertMagicNumber((ulong)MagicNumber);
   g_trade.SetMarginMode();
   g_trade.SetAsyncMode(false);
   g_trade.SetDeviationInPoints(CLOSE_DEVIATION_PTS);
//--- durumu geri yükle; mod bilinene kadar hiçbir komut uygulanmaz (g_mode = "")
   g_mode = "";
   g_liveAck = false;
   LoadCmdStore();
   LoadEvents();
   LoadChartMap();
   LoadVerifications();
//--- mod henüz bilinmiyor (g_mode = ""): geri yüklenen bot grafikleri tutulmaz (bot politikası)
   EnforceBotPolicy("bridge EA (re)started: mode unknown until the core answers");
   g_acctKey = AccountKey();
   RefreshKnown();
   if(!g_isTester && !EventSetMillisecondTimer(g_syncMs))
     {
      Print("could not start the timer");
      return INIT_FAILED;
     }
   PrintFormat("KomutaBridgeEA %s started: chart=%s magic=%I64d account=%s (%s) sync=%dms",
               EA_VERSION, _Symbol, MagicNumber, IsHedging() ? "hedging" : "netting", AccountTradeModeName(), g_syncMs);
   string why = "";
   if(!TradeAllowed(why))
      PrintFormat("WARNING: %s", why);
   if(g_isTester)
      Print("strategy tester: WebRequest is not available, sync disabled");
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_hInet != 0)
     {
      InternetCloseHandle(g_hInet);
      g_hInet = 0;
     }
   if(!g_isTester)
      ReleaseInstanceLock();
   SaveEvents();
   SaveCmdStore();
   GlobalVariablesFlush();
   PrintFormat("KomutaBridgeEA stopped (reason %d), %d event(s) queued", reason, g_eventCount);
  }

void OnTick()
  {
  }

void OnTimer()
  {
   CheckAttachVerifications();
   ProcessPendingDeals();
   RefreshKnown();
   Sync();
  }

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD)
      return;
   QueueDeal(trans.deal);
   ProcessPendingDeals();
  }
//+------------------------------------------------------------------+
