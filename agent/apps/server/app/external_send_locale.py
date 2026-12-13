"""Platform-owned dialogue text for an already authorized, prepared send."""
from dataclasses import dataclass

from dsh_plugin_sdk.localization import BASE_LOCALE


LEGACY_CANCEL = frozenset({"取消", "算了", "不用了", "不补了"})
LEGACY_CONFIRM_SEND = frozenset({"确认发送", "确认", "同意"})


@dataclass(frozen=True)
class SendText:
    """Complete, platform-owned sentences and exact standalone commands."""

    confirm: str
    cancel: str
    instructions: str
    cancelled: str
    cancel_uncertain: str
    cancel_changed: str
    raised_attachment: str
    confirm_changed: str
    accepted: str
    partly_accepted: str
    no_resend: str
    accepted_status: str
    failed_status: str
    waiting_label: str
    done_label: str
    failed_label: str
    mode_blocked: str
    attachment_label: str | None = None
    failure_fallback: str | None = None

    @property
    def guidance(self) -> str:
        return self.instructions.format(confirm=self.confirm, cancel=self.cancel)


_TEXT = {
    "zh-Hans": SendText(
        confirm="确认发送", cancel="取消",
        instructions="尚未发送。请核对完整摘要后单独回复“{confirm}”；修改内容请先回复“{cancel}”再重新准备。",
        cancelled="已取消待发送内容，本次没有发起发送。",
        cancel_uncertain="取消未确认，请核对发送状态。",
        cancel_changed="待确认内容已经变化，未取消新的候选。",
        raised_attachment="本轮带有新附件，未提交旧简报。请先取消旧简报后整理新文件，或移除新附件再单独确认旧简报。",
        confirm_changed="候选、用户输入或身份已变化，未提交旧确认；请核对最新简报。",
        accepted="发送服务已接受全部收件人；这不代表收件人已收到。",
        partly_accepted="发送服务仅接受部分收件人，请核对回执；不要重复发送。",
        no_resend="；未自动重发，请先核对发送回执，再决定是否重新准备。",
        accepted_status="发送服务已受理", failed_status="确认未成功", waiting_label="确认条件待核对",
        done_label="本轮执行", failed_label="确认未成功，待处理",
        mode_blocked="当前方式不执行待确认业务操作。请先用通用处理完成，或直接取消原操作。",
        attachment_label="待确认", failure_fallback="确认失败",
    ),
    "zh-Hant": SendText(
        confirm="確認傳送", cancel="取消傳送",
        instructions="尚未傳送。請核對完整摘要後單獨回覆「{confirm}」；如需修改，請先回覆「{cancel}」再重新準備。",
        cancelled="已取消待傳送內容，本次未發起傳送。",
        cancel_uncertain="取消尚未確認。請核對傳送狀態。",
        cancel_changed="待確認內容已變更，未取消新的待傳送內容。",
        raised_attachment="本輪包含新附件，未送出原草稿。請先取消原草稿，或移除新附件後再單獨確認。",
        confirm_changed="草稿、使用者輸入或身分已變更。未套用原確認，請核對最新摘要。",
        accepted="傳送服務已接受所有收件人。這不代表收件人已收到。",
        partly_accepted="傳送服務只接受部分收件人。請核對回執，切勿重複傳送。",
        no_resend="。未自動重送。請先核對回執，再決定是否重新準備。",
        accepted_status="傳送服務已受理", failed_status="確認未成功", waiting_label="等待核對確認條件",
        done_label="本輪執行", failed_label="確認未成功，等待處理",
        mode_blocked="目前模式無法處理待確認的傳送。請改用一般模式，或取消原操作。",
    ),
    "en": SendText(
        confirm="Confirm send", cancel="Cancel send",
        instructions="Nothing has been sent. Review the full summary and reply only “{confirm}” to send it. To make changes, reply “{cancel}” and prepare a new draft.",
        cancelled="The pending send was cancelled. Nothing was sent.",
        cancel_uncertain="Cancellation is unverified. Check the send status.",
        cancel_changed="The pending draft changed. The new draft was not cancelled.",
        raised_attachment="You added a new attachment, so the earlier draft was not sent. Cancel the earlier draft or remove the new attachment and confirm separately.",
        confirm_changed="The draft, your input, or your identity changed. The earlier confirmation was not applied. Review the latest summary.",
        accepted="The sending service accepted all recipients. This does not establish that they received the message.",
        partly_accepted="The sending service accepted only some recipients. Check the receipt and do not send it again.",
        no_resend=" No automatic retry was made. Check the receipt before preparing a new draft.",
        accepted_status="Accepted by the sending service", failed_status="Confirmation unsuccessful", waiting_label="Confirmation pending",
        done_label="Current run", failed_label="Confirmation unsuccessful, waiting for action",
        mode_blocked="This mode cannot process the pending send. Switch to general mode or cancel the original operation.",
    ),
    "es": SendText(
        confirm="Confirmar envío", cancel="Cancelar envío",
        instructions="Aún no se ha enviado nada. Revisa el resumen completo y responde solo «{confirm}» para enviarlo. Para hacer cambios, responde «{cancel}» y prepara otro borrador.",
        cancelled="Se canceló el envío pendiente. No se envió nada.",
        cancel_uncertain="No se ha verificado la cancelación. Comprueba el estado del envío.",
        cancel_changed="El borrador pendiente cambió. El nuevo borrador no se canceló.",
        raised_attachment="Hay un adjunto nuevo y no se envió el borrador anterior. Cancélalo o quita el adjunto nuevo y confirma por separado.",
        confirm_changed="Cambió el borrador, tu mensaje o tu identidad. No se aplicó la confirmación anterior. Revisa el resumen actual.",
        accepted="El servicio de envío aceptó a todos los destinatarios. Esto no acredita que recibieran el mensaje.",
        partly_accepted="El servicio de envío solo aceptó a algunos destinatarios. Comprueba el recibo y no repitas el envío.",
        no_resend=" No se reintentó el envío automáticamente. Comprueba el recibo antes de preparar otro borrador.",
        accepted_status="Aceptado por el servicio de envío", failed_status="No se pudo confirmar", waiting_label="Confirmación pendiente",
        done_label="Ejecución actual", failed_label="No se pudo confirmar, se requiere una acción",
        mode_blocked="Este modo no puede procesar el envío pendiente. Usa el modo general o cancela la operación original.",
    ),
    "fr": SendText(
        confirm="Confirmer l’envoi", cancel="Annuler l’envoi",
        instructions="Rien n’a été envoyé. Vérifiez le récapitulatif complet et répondez uniquement « {confirm} » pour envoyer. Pour modifier le contenu, répondez « {cancel} », puis préparez un nouveau brouillon.",
        cancelled="L’envoi en attente a été annulé. Rien n’a été envoyé.",
        cancel_uncertain="L’annulation n’a pas été vérifiée. Vérifiez l’état de l’envoi.",
        cancel_changed="Le brouillon en attente a changé. Le nouveau brouillon n’a pas été annulé.",
        raised_attachment="Une pièce jointe a été ajoutée. Le brouillon précédent n’a pas été envoyé. Annulez-le ou retirez la pièce jointe, puis confirmez séparément.",
        confirm_changed="Le brouillon, votre message ou votre identité a changé. La confirmation précédente n’a pas été appliquée. Vérifiez le récapitulatif actuel.",
        accepted="Le service d’envoi a accepté tous les destinataires. Cela ne prouve pas qu’ils ont reçu le message.",
        partly_accepted="Le service d’envoi a accepté seulement certains destinataires. Vérifiez le reçu et ne renvoyez pas le message.",
        no_resend=" Aucun renvoi automatique n’a été effectué. Vérifiez le reçu avant de préparer un nouveau brouillon.",
        accepted_status="Accepté par le service d’envoi", failed_status="Échec de la confirmation", waiting_label="Confirmation en attente",
        done_label="Exécution en cours", failed_label="Échec de la confirmation, action requise",
        mode_blocked="Ce mode ne peut pas traiter l’envoi en attente. Passez en mode général ou annulez l’opération initiale.",
    ),
    "de": SendText(
        confirm="Versand bestätigen", cancel="Versand abbrechen",
        instructions="Es wurde noch nichts gesendet. Prüfen Sie die vollständige Zusammenfassung und antworten Sie zum Senden nur mit „{confirm}“. Antworten Sie für Änderungen mit „{cancel}“ und erstellen Sie einen neuen Entwurf.",
        cancelled="Der ausstehende Versand wurde abgebrochen. Es wurde nichts gesendet.",
        cancel_uncertain="Der Abbruch ist nicht bestätigt. Prüfen Sie den Versandstatus.",
        cancel_changed="Der ausstehende Entwurf wurde geändert. Der neue Entwurf wurde nicht verworfen.",
        raised_attachment="Sie haben einen Anhang hinzugefügt. Der alte Entwurf wurde nicht versendet. Verwerfen Sie ihn oder entfernen Sie den neuen Anhang und bestätigen Sie separat.",
        confirm_changed="Der Entwurf, Ihre Eingabe oder Ihre Identität wurde geändert. Die alte Bestätigung wurde nicht übernommen. Prüfen Sie die aktuelle Zusammenfassung.",
        accepted="Der Versanddienst hat alle Empfänger akzeptiert. Damit ist der Empfang der Nachricht nicht bestätigt.",
        partly_accepted="Der Versanddienst hat nur einige Empfänger akzeptiert. Prüfen Sie die Rückmeldung und senden Sie nicht erneut.",
        no_resend=" Es gab keinen automatischen Neuversand. Prüfen Sie die Rückmeldung, bevor Sie einen neuen Entwurf erstellen.",
        accepted_status="Vom Versanddienst angenommen", failed_status="Bestätigung fehlgeschlagen", waiting_label="Bestätigung ausstehend",
        done_label="Aktuelle Ausführung", failed_label="Bestätigung fehlgeschlagen, Aktion erforderlich",
        mode_blocked="In diesem Modus kann der ausstehende Versand nicht verarbeitet werden. Wechseln Sie zum allgemeinen Modus oder brechen Sie den Vorgang ab.",
    ),
    "pt-BR": SendText(
        confirm="Confirmar envio", cancel="Cancelar envio",
        instructions="Nada foi enviado. Confira o resumo completo e responda somente “{confirm}” para enviar. Para fazer alterações, responda “{cancel}” e prepare outro rascunho.",
        cancelled="O envio pendente foi cancelado. Nada foi enviado.",
        cancel_uncertain="O cancelamento não foi verificado. Confira o status do envio.",
        cancel_changed="O rascunho pendente foi alterado. O novo rascunho não foi cancelado.",
        raised_attachment="Você adicionou um anexo. O rascunho anterior não foi enviado. Cancele-o ou remova o novo anexo e confirme separadamente.",
        confirm_changed="O rascunho, sua mensagem ou sua identidade mudou. A confirmação anterior não foi aplicada. Confira o resumo atual.",
        accepted="O serviço de envio aceitou todos os destinatários. Isso não confirma que eles receberam a mensagem.",
        partly_accepted="O serviço de envio aceitou apenas alguns destinatários. Confira o comprovante e não repita o envio.",
        no_resend=" Não houve reenvio automático. Confira o comprovante antes de preparar outro rascunho.",
        accepted_status="Aceito pelo serviço de envio", failed_status="Falha na confirmação", waiting_label="Confirmação pendente",
        done_label="Execução atual", failed_label="Falha na confirmação, ação necessária",
        mode_blocked="Este modo não pode processar o envio pendente. Use o modo geral ou cancele a operação original.",
    ),
    "ja": SendText(
        confirm="送信を確認", cancel="送信を取り消す",
        instructions="まだ送信していません。概要をすべて確認し、送信する場合は「{confirm}」とのみ返信してください。修正する場合は「{cancel}」と返信してから下書きを作り直してください。",
        cancelled="保留中の送信を取り消しました。送信は行われていません。",
        cancel_uncertain="取り消しを確認できませんでした。送信状況を確認してください。",
        cancel_changed="保留中の下書きが変更されました。新しい下書きは取り消されていません。",
        raised_attachment="新しい添付ファイルがあるため、前の下書きは送信していません。取り消すか、新しい添付ファイルを外して個別に確認してください。",
        confirm_changed="下書き、入力内容、または利用者の情報が変わりました。前の確認は適用されていません。最新の概要を確認してください。",
        accepted="送信サービスはすべての宛先を受け付けました。受信が確認されたわけではありません。",
        partly_accepted="送信サービスが受け付けたのは一部の宛先だけです。受付結果を確認し、再送しないでください。",
        no_resend=" 自動再送は行っていません。新しい下書きを作る前に受付結果を確認してください。",
        accepted_status="送信サービスが受付済み", failed_status="確認に失敗しました", waiting_label="確認待ち",
        done_label="今回の実行", failed_label="確認に失敗しました。対応が必要です",
        mode_blocked="現在のモードでは保留中の送信を処理できません。通常モードに切り替えるか、元の操作を取り消してください。",
    ),
    "ru": SendText(
        confirm="Подтвердить отправку", cancel="Отменить отправку",
        instructions="Сообщение ещё не отправлено. Проверьте полную сводку и ответьте только «{confirm}», чтобы отправить его. Для изменений ответьте «{cancel}» и создайте новый черновик.",
        cancelled="Ожидающая отправка отменена. Сообщение не отправлено.",
        cancel_uncertain="Отмена не подтверждена. Проверьте состояние отправки.",
        cancel_changed="Ожидающий черновик изменился. Новый черновик не был отменён.",
        raised_attachment="Добавлено новое вложение. Прежний черновик не отправлен. Отмените его или удалите новое вложение и подтвердите отправку отдельно.",
        confirm_changed="Изменились черновик, введённый текст или данные пользователя. Прежнее подтверждение не применено. Проверьте актуальную сводку.",
        accepted="Служба отправки приняла всех получателей. Это не подтверждает получение сообщения.",
        partly_accepted="Служба отправки приняла только часть получателей. Проверьте квитанцию и не отправляйте сообщение повторно.",
        no_resend=" Автоматической повторной отправки не было. Проверьте квитанцию, прежде чем создавать новый черновик.",
        accepted_status="Принято службой отправки", failed_status="Не удалось подтвердить", waiting_label="Ожидание подтверждения",
        done_label="Текущее выполнение", failed_label="Не удалось подтвердить, требуется действие",
        mode_blocked="В этом режиме нельзя обработать ожидающую отправку. Перейдите в общий режим или отмените исходную операцию.",
    ),
    "ar": SendText(
        confirm="تأكيد الإرسال", cancel="إلغاء الإرسال",
        instructions="لم يُرسل شيء بعد. راجع الملخص الكامل وردّ بعبارة «{confirm}» فقط للإرسال. لإجراء تعديلات، ردّ بعبارة «{cancel}» ثم أعد إعداد المسودة.",
        cancelled="أُلغي الإرسال المعلّق. لم يُرسل شيء.",
        cancel_uncertain="لم يُتحقق من الإلغاء. راجع حالة الإرسال.",
        cancel_changed="تغيّرت المسودة المعلّقة. لم تُلغَ المسودة الجديدة.",
        raised_attachment="أضفت مرفقًا جديدًا، لذا لم تُرسل المسودة السابقة. ألغِ المسودة أو أزل المرفق الجديد وأكّد الإرسال في ردّ منفصل.",
        confirm_changed="تغيّرت المسودة أو رسالتك أو هويتك. لم يُطبّق التأكيد السابق. راجع أحدث ملخص.",
        accepted="قبلت خدمة الإرسال جميع المستلمين. ولا يؤكد ذلك أنهم تسلّموا الرسالة.",
        partly_accepted="قبلت خدمة الإرسال بعض المستلمين فقط. راجع الإيصال ولا تُعد الإرسال.",
        no_resend=" لم تُعد محاولة الإرسال تلقائيًا. راجع الإيصال قبل إعداد مسودة جديدة.",
        accepted_status="قبلت خدمة الإرسال الطلب", failed_status="لم ينجح التأكيد", waiting_label="بانتظار التأكيد",
        done_label="التنفيذ الحالي", failed_label="لم ينجح التأكيد ويلزم إجراء",
        mode_blocked="لا يمكن معالجة الإرسال المعلّق في هذا الوضع. انتقل إلى الوضع العام أو ألغِ العملية الأصلية.",
    ),
    "ko": SendText(
        confirm="전송 확인", cancel="전송 취소",
        instructions="아직 전송하지 않았습니다. 전체 요약을 확인한 뒤 전송하려면 ‘{confirm}’이라고만 답장하세요. 수정하려면 ‘{cancel}’라고 답장한 뒤 새 초안을 준비하세요.",
        cancelled="대기 중인 전송을 취소했습니다. 전송된 내용은 없습니다.",
        cancel_uncertain="취소 여부를 확인하지 못했습니다. 전송 상태를 확인하세요.",
        cancel_changed="대기 중인 초안이 변경되었습니다. 새 초안은 취소되지 않았습니다.",
        raised_attachment="새 첨부 파일이 추가되어 이전 초안을 전송하지 않았습니다. 이전 초안을 취소하거나 새 첨부 파일을 삭제한 뒤 따로 확인하세요.",
        confirm_changed="초안, 입력 내용 또는 사용자 정보가 변경되었습니다. 이전 확인은 적용되지 않았습니다. 최신 요약을 확인하세요.",
        accepted="전송 서비스가 모든 수신자를 접수했습니다. 수신자가 메시지를 받았다는 뜻은 아닙니다.",
        partly_accepted="전송 서비스가 일부 수신자만 접수했습니다. 접수 결과를 확인하고 다시 전송하지 마세요.",
        no_resend=" 자동으로 다시 전송하지 않았습니다. 새 초안을 준비하기 전에 접수 결과를 확인하세요.",
        accepted_status="전송 서비스 접수 완료", failed_status="확인 실패", waiting_label="확인 대기 중",
        done_label="현재 실행", failed_label="확인 실패, 조치 필요",
        mode_blocked="현재 모드에서는 대기 중인 전송을 처리할 수 없습니다. 일반 모드로 전환하거나 원래 작업을 취소하세요.",
    ),
}


def pending_send_text(pending) -> SendText | None:
    if not isinstance(pending, dict) or pending.get("kind") != "plugin_confirmation" or pending.get("confirmation_kind") != "external_send":
        return None
    locale = pending.get("response_locale")
    return _TEXT.get(locale, _TEXT[BASE_LOCALE]) if isinstance(locale, str) else _TEXT[BASE_LOCALE]


def cancels_pending(text: str, pending) -> bool:
    cleaned = (text or "").strip()
    if cleaned in LEGACY_CANCEL:
        return True
    display = pending_send_text(pending)
    return display is not None and cleaned == display.cancel


def confirms_send(text: str, display: SendText) -> bool:
    cleaned = (text or "").strip()
    return cleaned in LEGACY_CONFIRM_SEND or cleaned == display.confirm


def send_preview_guidance(display: SendText) -> str:
    if display is _TEXT[BASE_LOCALE]:
        return "尚未发送。请逐项核对后单独回复“确认发送”；取消请回复“取消”。"
    return display.guidance
