"""Owned editor clarification text; no model, configuration or business guessing."""
from dsh_plugin_sdk.localization import LocaleSnapshot

_QUESTIONS = {
    'zh-Hant': '暫時無法解析這次修改。請說明要調整目標、輸入、步驟、輸出或引用資源的哪一部分；尚未套用任何修改。',
    'en': 'This change could not be parsed right now. Please clarify which goal, inputs, steps, outputs or referenced resources you want to change. No changes have been applied.',
    'es': 'No se pudo interpretar este cambio. Indica qué objetivo, entradas, pasos, resultados o recursos de referencia quieres modificar. No se ha aplicado ningún cambio.',
    'fr': 'Cette modification n’a pas pu être interprétée. Précisez l’objectif, les entrées, les étapes, les résultats ou les ressources référencées à modifier. Aucune modification n’a été appliquée.',
    'de': 'Diese Änderung konnte gerade nicht ausgewertet werden. Bitte erläutern Sie, welches Ziel, welche Eingaben, Schritte, Ausgaben oder referenzierten Ressourcen Sie ändern möchten. Es wurden keine Änderungen angewendet.',
    'pt-BR': 'Não foi possível interpretar esta alteração agora. Esclareça qual objetivo, entradas, etapas, saídas ou recursos de referência deseja alterar. Nenhuma alteração foi aplicada.',
    'ja': '今回の変更を解析できませんでした。目標、入力、手順、出力、参照リソースのどの部分を変更するか説明してください。変更はまだ適用されていません。',
    'ru': 'Не удалось распознать это изменение. Уточните, какую цель, входные данные, шаги, результаты или используемые ресурсы нужно изменить. Изменения не применены.',
    'ar': 'تعذّر تفسير هذا التعديل حاليًا. يرجى توضيح الهدف أو المدخلات أو الخطوات أو المخرجات أو الموارد المرجعية التي تريد تعديلها. لم يُطبّق أي تعديل.',
    'ko': '이번 변경 요청을 해석하지 못했습니다. 목표, 입력, 단계, 출력 또는 참조 리소스 중 어느 부분을 변경할지 설명해 주세요. 아직 변경 사항은 적용되지 않았습니다.',
}


def edit_failure_clarification(snapshot: LocaleSnapshot) -> dict | None:
    """None preserves the existing Chinese parser; all other UI languages ask safely.

    Natural-language overrides remain in the model prompt. They are never guessed
    here, nor can arbitrary response-locale text become executable instructions.
    """
    snapshot = LocaleSnapshot.from_dict(snapshot.to_dict())
    question = _QUESTIONS.get(snapshot.response_locale) or _QUESTIONS.get(snapshot.ui_locale)
    if question is None and snapshot.response_locale != 'zh-Hans':
        question = _QUESTIONS['en']
    if question is None:
        return None
    return {'patch': {}, 'summary': '', 'questions': [question], 'offtopic': False}
