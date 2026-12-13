import {UI_TRANSLATIONS} from '../../../../packages/dsh-ui/localization.mjs';
import {PAGINATION_MESSAGES} from '../../../../packages/dsh-ui/pagination.mjs';
import {NOTICE_MESSAGES} from '../../../../packages/dsh-ui/notice.mjs';
import {DOM_CONTROL_TRANSLATIONS} from '../../../../packages/dsh-ui/localization-dom.mjs';
/** Platform-owned common language text. No business terminology or prompt. */
const rows={
 "zh-Hans": [
  "语言",
  "显示语言",
  "跟随系统",
  "用于界面和默认回复；可在对话中另行指定输出语言。",
  "多语言暂未启用，当前使用简体中文。",
  "正在保存…",
  "语言偏好已保存。",
  "保存失败，原生效语言保持；所选草稿已保留。",
  "选择已在其他客户端更新，请核对后重试。",
  "重试保存",
  "原偏好暂不可用，已按系统规则回退；偏好仍保留。",
  "多语言暂不可用，当前使用简体中文；已有偏好仍保留。"
 ],
 "zh-Hant": [
  "語言",
  "顯示語言",
  "跟隨系統",
  "用於介面和預設回覆；可在對話中另行指定輸出語言。",
  "多語言暫未啟用，目前使用簡體中文。",
  "正在儲存…",
  "語言偏好已儲存。",
  "儲存失敗，原生效語言維持；所選草稿已保留。",
  "選擇已在其他用戶端更新，請核對後重試。",
  "重試儲存",
  "原偏好暫不可用，已依系統規則切換；偏好仍保留。",
  "多語言暫時無法使用，目前使用簡體中文；既有偏好仍保留。"
 ],
 "en": [
  "Language",
  "Display language",
  "Follow system",
  "Applies to the interface and default replies. You can request another output language in chat.",
  "Multilingual support is currently off. Simplified Chinese is in use.",
  "Saving…",
  "Language preference saved.",
  "Save failed. The active language is unchanged; your selection is retained.",
  "The choice changed in another client. Review it and try again.",
  "Retry save",
  "Your preference is currently unavailable. The system fallback is in use; your preference is retained.",
  "Multilingual support is temporarily unavailable. Simplified Chinese is in use; your preference is retained."
 ],
 "es": [
  "Idioma",
  "Idioma de la interfaz",
  "Seguir el sistema",
  "Se aplica a la interfaz y a las respuestas predeterminadas. Puedes pedir otro idioma en el chat.",
  "El soporte multilingüe está desactivado. Se usa chino simplificado.",
  "Guardando…",
  "Preferencia de idioma guardada.",
  "No se pudo guardar. El idioma activo no cambia; se conserva tu selección.",
  "La selección cambió en otro cliente. Revísala e inténtalo de nuevo.",
  "Reintentar guardar",
  "Tu preferencia no está disponible. Se aplica la alternativa del sistema; se conserva tu preferencia.",
  "El soporte multilingüe no está disponible temporalmente. Se usa chino simplificado y se conserva tu preferencia."
 ],
 "fr": [
  "Langue",
  "Langue d’affichage",
  "Suivre le système",
  "S’applique à l’interface et aux réponses par défaut. Vous pouvez demander une autre langue dans la conversation.",
  "Le mode multilingue est désactivé. Le chinois simplifié est utilisé.",
  "Enregistrement…",
  "Préférence de langue enregistrée.",
  "Échec de l’enregistrement. La langue active reste inchangée ; votre sélection est conservée.",
  "Le choix a changé sur un autre client. Vérifiez-le et réessayez.",
  "Réessayer l’enregistrement",
  "Votre préférence est indisponible. La langue de repli du système est utilisée ; votre préférence est conservée.",
  "Le mode multilingue est temporairement indisponible. Le chinois simplifié est utilisé ; votre préférence est conservée."
 ],
 "de": [
  "Sprache",
  "Anzeigesprache",
  "Systemeinstellung verwenden",
  "Gilt für die Oberfläche und Standardantworten. Im Chat können Sie eine andere Ausgabesprache anfordern.",
  "Die mehrsprachige Unterstützung ist deaktiviert. Vereinfachtes Chinesisch wird verwendet.",
  "Wird gespeichert…",
  "Spracheinstellung gespeichert.",
  "Speichern fehlgeschlagen. Die aktive Sprache bleibt unverändert; Ihre Auswahl bleibt erhalten.",
  "Die Auswahl wurde in einem anderen Client geändert. Bitte prüfen und erneut versuchen.",
  "Speichern erneut versuchen",
  "Ihre Einstellung ist derzeit nicht verfügbar. Die Systemsprache wird verwendet; Ihre Einstellung bleibt erhalten.",
  "Die Mehrsprachenfunktion ist vorübergehend nicht verfügbar. Vereinfachtes Chinesisch wird verwendet; Ihre Einstellung bleibt gespeichert."
 ],
 "pt-BR": [
  "Idioma",
  "Idioma da interface",
  "Seguir o sistema",
  "Aplica-se à interface e às respostas padrão. Você pode pedir outro idioma na conversa.",
  "O suporte a vários idiomas está desativado. O chinês simplificado está em uso.",
  "Salvando…",
  "Preferência de idioma salva.",
  "Falha ao salvar. O idioma ativo não mudou; sua seleção foi mantida.",
  "A escolha mudou em outro cliente. Confira e tente novamente.",
  "Tentar salvar novamente",
  "Sua preferência está indisponível. O idioma alternativo do sistema está em uso; sua preferência foi mantida.",
  "O suporte a vários idiomas está temporariamente indisponível. O chinês simplificado está em uso; sua preferência foi mantida."
 ],
 "ja": [
  "言語",
  "表示言語",
  "システムに従う",
  "画面と既定の返信に適用します。会話では別の出力言語を指定できます。",
  "多言語機能は現在無効です。簡体字中国語を使用しています。",
  "保存中…",
  "言語設定を保存しました。",
  "保存できませんでした。有効な言語は変更せず、選択内容を保持しています。",
  "別のクライアントで設定が変更されました。確認して再試行してください。",
  "保存を再試行",
  "選択した言語は現在利用できないため、システムの代替言語を使用しています。設定は保持しています。",
  "多言語機能を一時的に利用できません。簡体字中国語で表示し、言語設定は保持しています。"
 ],
 "ru": [
  "Язык",
  "Язык интерфейса",
  "Как в системе",
  "Применяется к интерфейсу и ответам по умолчанию. В чате можно запросить другой язык ответа.",
  "Многоязычная поддержка отключена. Используется упрощённый китайский.",
  "Сохранение…",
  "Языковая настройка сохранена.",
  "Не удалось сохранить. Активный язык не изменён; ваш выбор сохранён в форме.",
  "Выбор изменён в другом клиенте. Проверьте его и повторите попытку.",
  "Повторить сохранение",
  "Выбранный язык недоступен. Используется резервный язык системы; ваша настройка сохранена.",
  "Многоязычный режим временно недоступен. Используется упрощённый китайский; ваш выбор сохранён."
 ],
 "ar": [
  "اللغة",
  "لغة العرض",
  "اتباع النظام",
  "تُطبّق على الواجهة والردود الافتراضية. يمكنك طلب لغة إخراج أخرى في المحادثة.",
  "دعم اللغات المتعددة معطّل حالياً. تُستخدم الصينية المبسطة.",
  "جارٍ الحفظ…",
  "تم حفظ تفضيل اللغة.",
  "تعذّر الحفظ. لم تتغير اللغة الفعّالة، وتم الاحتفاظ باختيارك في النموذج.",
  "تغيّر الاختيار في عميل آخر. راجعه ثم أعد المحاولة.",
  "إعادة محاولة الحفظ",
  "تفضيلك غير متاح حالياً. تُستخدم لغة النظام البديلة، مع الاحتفاظ بتفضيلك.",
  "الدعم متعدد اللغات غير متاح مؤقتاً. تُستخدم الصينية المبسطة مع الاحتفاظ بتفضيلك."
 ],
 "ko": [
  "언어",
  "표시 언어",
  "시스템 설정 따르기",
  "화면과 기본 답변에 적용됩니다. 대화에서 다른 출력 언어를 요청할 수 있습니다.",
  "다국어 기능이 꺼져 있어 현재 중국어 간체를 사용합니다.",
  "저장 중…",
  "언어 설정을 저장했습니다.",
  "저장하지 못했습니다. 적용 중인 언어는 그대로이며 선택한 내용은 유지됩니다.",
  "다른 클라이언트에서 설정이 변경되었습니다. 확인한 뒤 다시 시도하세요.",
  "저장 다시 시도",
  "선택한 언어를 현재 사용할 수 없어 시스템 대체 언어를 사용합니다. 설정은 유지됩니다.",
  "다국어 기능을 일시적으로 사용할 수 없습니다. 중국어 간체를 사용하며 언어 설정은 유지됩니다."
 ]
};
const keys=["title", "display", "follow", "hint", "off", "saving", "saved", "failed", "conflict", "retry", "unavailable", "degraded"];
export const COMMON_BASE=Object.freeze(Object.fromEntries(keys.map((key,index)=>['language.'+key,rows['zh-Hans'][index]])));
export const LANGUAGE_NAMES=Object.freeze({"zh-Hans": "简体中文", "zh-Hant": "繁體中文", "en": "English", "es": "Español", "fr": "Français", "de": "Deutsch", "pt-BR": "Português (Brasil)", "ja": "日本語", "ru": "Русский", "ar": "العربية", "ko": "한국어"});
export function registerCommon(client){const namespace='platform.common',generation='builtin-v8';client.setNamespaceGeneration(namespace,generation);for(const [locale,values] of Object.entries(rows)){client.registerBundle(namespace,generation,{schema_version:1,namespace,locale,resource_version:generation,messages:{...Object.fromEntries(keys.map((key,index)=>['language.'+key,values[index]])),...UI_TRANSLATIONS[locale],...(locale==='zh-Hans'?{...PAGINATION_MESSAGES,...NOTICE_MESSAGES}:DOM_CONTROL_TRANSLATIONS[locale])}});}}
