import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'
import { ArrowRight, BookOpen, Sprout } from 'lucide-react'
import { request } from './api'
import { usePreferences, type Action } from './preferences'

type Recognition = {
  lang: string
  continuous: boolean
  interimResults: boolean
  start(): void
  abort(): void
  onresult: ((event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null
  onerror: ((event: { error: string }) => void) | null
  onend: (() => void) | null
  onstart: (() => void) | null
}
type SpeechWindow = Window & { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition }
type Reply = { answer: string; sources: string[]; action?: Action; mode: string }

async function pcmWav(clip: Blob) {
  const context = new AudioContext({ sampleRate: 16000 })
  try {
    const audio = await context.decodeAudioData(await clip.arrayBuffer())
    const samples = audio.getChannelData(0)
    const buffer = new ArrayBuffer(44 + samples.length * 2)
    const view = new DataView(buffer)
    for (const [offset, value] of [[0, 'RIFF'], [8, 'WAVEfmt '], [36, 'data']] as const) {
      for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i))
    }
    view.setUint32(4, buffer.byteLength - 8, true)
    view.setUint32(16, 16, true)
    view.setUint16(20, 1, true)
    view.setUint16(22, 1, true)
    view.setUint32(24, audio.sampleRate, true)
    view.setUint32(28, audio.sampleRate * 2, true)
    view.setUint16(32, 2, true)
    view.setUint16(34, 16, true)
    view.setUint32(40, samples.length * 2, true)
    let peak = 0
    for (let i = 0; i < samples.length; i++) peak = Math.max(peak, Math.abs(samples[i]))
    if (peak < 0.0005) throw new Error('silent-capture')
    const gain = Math.min(12, 0.85 / peak)
    for (let i = 0; i < samples.length; i++) {
      view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, samples[i] * gain)) * 32767, true)
    }
    return new Uint8Array(buffer)
  } finally {
    await context.close().catch(() => {})
  }
}

export default function ChatAssistant() {
  const { language, apply, t } = usePreferences()
  const [question, setQuestion] = useState('')
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState<'local' | 'gemini'>('gemini')
  const [history, setHistory] = useState<{ question: string; reply: Reply }[]>([])
  const [voice, setVoice] = useState<'idle' | 'starting' | 'listening'>('idle')
  const [voiceError, setVoiceError] = useState('')
  const active = useRef<Recognition | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const recordingTimer = useRef<number | undefined>(undefined)
  const recordingCleanup = useRef<(() => void) | undefined>(undefined)
  const mounted = useRef(true)
  const startTimer = useRef<number | undefined>(undefined)
  const pending = useRef(false)
  const speechWindow = window as SpeechWindow
  const Speech = speechWindow.SpeechRecognition || speechWindow.webkitSpeechRecognition
  const cloudVoice = /Firefox\/|FxiOS\//i.test(navigator.userAgent) || !Speech
  const canSpeak = cloudVoice ? typeof navigator.mediaDevices?.getUserMedia === 'function' && typeof window.MediaRecorder === 'function' : Boolean(Speech)
  useEffect(() => () => {
    mounted.current = false
    window.clearTimeout(recordingTimer.current)
    recordingCleanup.current?.()
    if (recorder.current) {
      recorder.current.onstop = null
      recorder.current.stream.getTracks().forEach(track => track.stop())
    }
    window.clearTimeout(startTimer.current)
    if (active.current) {
      active.current.onresult = active.current.onerror = active.current.onend = active.current.onstart = null
      active.current.abort()
    }
    window.speechSynthesis?.cancel()
  }, [])
  const mutation = useMutation({
    mutationFn: ({ text, channel }: { text: string; channel: 'text' | 'voice' }) =>
      request<Reply>('/assistant/ask', { method: 'POST', body: JSON.stringify({ question: text, language, channel, mode }) }),
    onSuccess: (reply, { text }) => {
      if (reply.action) apply(reply.action)
      setHistory(items => [...items, { question: text, reply }])
      setQuestion('')
    },
    onSettled: () => { pending.current = false },
  })
  const send = useRef(mutation.mutate)
  send.current = mutation.mutate
  function submit(event: FormEvent) {
    event.preventDefault()
    if (question.trim().length >= 3 && !pending.current) {
      pending.current = true
      mutation.mutate({ text: question.trim(), channel: 'text' })
    }
  }
  function toggleMicrophone() {
    if (cloudVoice) {
      if (recorder.current?.state === 'recording') recorder.current.stop()
      else if (voice === 'idle' && !pending.current && canSpeak) void recordClip()
      return
    }
    if (active.current) { active.current.abort(); return }
    if (!Speech) return
    setVoiceError('')
    setDraft('')
    if (!window.isSecureContext) { setVoiceError('insecure'); return }
    const recognition = new Speech()
    active.current = recognition
    recognition.continuous = true
    recognition.interimResults = true
    recognition.lang = language === 'en' ? 'en-US' : 'es-PE'
    recognition.onresult = event => {
      if (active.current !== recognition) return
      const result = event.results[event.resultIndex]
      const text = result?.[0]?.transcript.trim().slice(0, 500)
      if (!result?.isFinal) { setDraft(text || ''); return }
      setDraft('')
      if (text && text.length >= 3 && !pending.current) {
        pending.current = true
        setQuestion(text)
        send.current({ text, channel: 'voice' })
      }
    }
    function finish() {
      if (active.current !== recognition) return
      window.clearTimeout(startTimer.current)
      active.current = null
      setVoice('idle')
    }
    recognition.onstart = () => {
      if (active.current !== recognition) return
      window.clearTimeout(startTimer.current)
      setVoice('listening')
    }
    recognition.onerror = event => {
      if (active.current !== recognition) return
      if (event.error !== 'aborted') setVoiceError(event.error)
      finish()
    }
    recognition.onend = finish
    try {
      setVoice('starting')
      startTimer.current = window.setTimeout(() => {
        setVoiceError('timeout')
        finish()
        recognition.abort()
      }, 15000)
      recognition.start()
      // Some embedded browsers block access without emitting a speech error.
      void navigator.permissions?.query({ name: 'microphone' as PermissionName }).then(permission => {
        if (permission.state === 'denied' && active.current === recognition) {
          setVoiceError('not-allowed')
          finish()
          recognition.abort()
        }
      }).catch(() => { /* Browsers without this permission query emit speech events instead. */ })
    } catch {
      finish()
      setVoiceError('start-failed')
    }
  }
  async function recordClip() {
    setVoiceError('')
    setDraft('')
    setVoice('starting')
    let stream: MediaStream | undefined
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (!mounted.current) { stream.getTracks().forEach(track => track.stop()); return }
      const mimeType = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/mp4'].find(type => MediaRecorder.isTypeSupported(type))
      if (!mimeType) throw new Error('unsupported')
      const capture = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32000 })
      recorder.current = capture
      const chunks: Blob[] = []
      let lastPreview = 0
      let preview: AbortController | undefined
      const started = performance.now()
      const meter = new AudioContext()
      const source = meter.createMediaStreamSource(stream)
      const analyser = meter.createAnalyser()
      source.connect(analyser)
      const levels = new Float32Array(analyser.fftSize)
      let lastSpeech = 0
      const monitor = window.setInterval(() => {
        if (capture.state !== 'recording') return
        analyser.getFloatTimeDomainData(levels)
        const now = performance.now()
        const rms = Math.sqrt(levels.reduce((sum, sample) => sum + sample * sample, 0) / levels.length)
        if (rms > 0.012) lastSpeech = now
        if (lastSpeech && now - lastSpeech >= 900) capture.stop()
      }, 100)
      recordingCleanup.current = () => {
        preview?.abort()
        window.clearInterval(monitor)
        source.disconnect()
        void meter.close().catch(() => {})
      }
      async function transcript(signal?: AbortSignal) {
        const bytes = await pcmWav(new Blob(chunks, { type: mimeType }))
        if (bytes.length > 525000) throw new Error('oversize')
        let binary = ''
        for (const byte of bytes) binary += String.fromCharCode(byte)
        if (signal?.aborted) return ''
        const result = await request<{ text: string }>('/assistant/transcribe', {
          method: 'POST', signal, body: JSON.stringify({ audio: btoa(binary), mime_type: 'audio/wav', preview: Boolean(signal) }),
        })
        return result.text.trim().slice(0, 500)
      }
      capture.ondataavailable = event => {
        if (event.data.size) chunks.push(event.data)
        const elapsed = performance.now() - started
        if (capture.state !== 'recording' || !chunks.length || preview || elapsed - lastPreview < 2200) return
        lastPreview = elapsed
        const controller = new AbortController()
        preview = controller
        void transcript(controller.signal).then(text => {
          if (text && !controller.signal.aborted && mounted.current && recorder.current === capture) setDraft(text)
        }).catch(() => {
          // Some encoders cannot decode an unfinished clip; the final clip still runs.
        }).finally(() => { if (preview === controller) preview = undefined })
      }
      capture.onstop = async () => {
        recordingCleanup.current?.()
        recordingCleanup.current = undefined
        window.clearTimeout(recordingTimer.current)
        capture.stream.getTracks().forEach(track => track.stop())
        recorder.current = null
        if (!mounted.current) return
        setVoice('idle')
        if (!chunks.length || pending.current) return
        pending.current = true
        setTranscribing(true)
        try {
          const text = await transcript()
          if (!mounted.current) return
          if (text.length < 3) { setVoiceError('no-transcript'); pending.current = false; return }
          setQuestion(text)
          send.current({ text, channel: 'voice' })
        } catch (error) {
          pending.current = false
          if (mounted.current) setVoiceError(error instanceof Error && error.message === 'silent-capture' ? 'silent-capture' : 'transcription')
        } finally {
          if (mounted.current) { setDraft(''); setTranscribing(false) }
        }
      }
      capture.start(550)
      setVoice('listening')
      recordingTimer.current = window.setTimeout(() => { if (capture.state === 'recording') capture.stop() }, 8000)
    } catch (error) {
      recordingCleanup.current?.()
      recordingCleanup.current = undefined
      stream?.getTracks().forEach(track => track.stop())
      recorder.current = null
      if (!mounted.current) return
      setVoice('idle')
      setVoiceError(error instanceof DOMException && error.name === 'NotAllowedError' ? 'not-allowed' : 'audio-capture')
    }
  }
  const [transcribing, setTranscribing] = useState(false)
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.altKey && event.shiftKey && event.code === 'KeyM' && !event.repeat) {
        event.preventDefault()
        toggleMicrophone()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  })
  useEffect(() => { active.current?.abort() }, [language])
  function speak(answer: string) {
    active.current?.abort()
    window.speechSynthesis.cancel()
    const utterance = new SpeechSynthesisUtterance(answer)
    utterance.lang = language === 'en' ? 'en-US' : 'es-PE'
    window.speechSynthesis.speak(utterance)
  }
  const voiceMessage = (() => {
    switch (voiceError) {
      case 'not-allowed':
      case 'service-not-allowed':
        return t('El navegador bloqueó el micrófono o el dictado. Abre la configuración del sitio junto a la dirección, permite el micrófono y recarga. Si el navegador integrado no ofrece ese permiso, abre la dirección en Chrome.', 'The browser blocked the microphone or dictation. Open site settings next to the address bar, allow the microphone, and reload. If the embedded browser has no permission control, open the address in Chrome.')
      case 'audio-capture': return t('No se detectó un micrófono disponible. Revisa el dispositivo de entrada de Windows.', 'No microphone was available. Check your Windows input device.')
      case 'network': return t('El servicio de dictado no respondió. Revisa la conexión o prueba en Chrome.', 'The dictation service did not respond. Check your connection or try Chrome.')
      case 'no-speech': return t('No se detectó voz. Revisa el micrófono seleccionado y vuelve a intentarlo.', 'No speech was detected. Check the selected microphone and try again.')
      case 'silent-capture': return t('La grabación llegó casi en silencio. Revisa el nivel de entrada del micrófono en Windows.', 'The recording was nearly silent. Check the microphone input level in Windows.')
      case 'no-transcript': return t('Se capturó audio, pero Gemini no devolvió palabras reconocibles. Habla después de que aparezca «Grabando».', 'Audio was captured, but Gemini returned no recognizable words. Speak after “Recording” appears.')
      case 'transcription': return t('Gemini no pudo transcribir el audio. Revisa la configuración de Gemini o escribe el mensaje.', 'Gemini could not transcribe the audio. Check the Gemini configuration or type your message.')
      case 'insecure': return t('Abre la aplicación en localhost o HTTPS para usar el micrófono.', 'Open the app on localhost or HTTPS to use the microphone.')
      case 'timeout': return t('El micrófono no inició. Revisa si hay un aviso de permiso pendiente y vuelve a intentarlo.', 'The microphone did not start. Check for a pending permission prompt and try again.')
      default: return voiceError ? t('No se pudo iniciar el dictado. Vuelve a intentarlo o escribe el mensaje.', 'Dictation could not start. Try again or type your message.') : ''
    }
  })()
  return <>
    <div className="page-header"><div><span className="eyebrow">AGROVISIÓN</span><h1>{t('Asistente de AgroVisión', 'AgroVisión assistant')}</h1><p>{t('Habla o escribe para hacer una consulta o cambiar tus preferencias.', 'Speak or type to ask a question or change your preferences.')}</p></div></div>
    <div className="assistant-layout"><section className="panel">
      <div className="panel-heading"><div><h2>{t('Consulta tus resultados', 'Explore your results')}</h2><p>{t('Escribe o activa el micrófono para hablar sin pulsar un botón en cada mensaje.', 'Type or enable the microphone to speak without pressing a button for each message.')}</p></div></div>
      <div className="preference-controls"><label htmlFor="chat-mode">{t('Modo de consulta', 'Query mode')}</label>
        <select id="chat-mode" value={mode} disabled={mutation.isPending || voice === 'listening'} onChange={event => setMode(event.target.value === 'local' ? 'local' : 'gemini')}>
          <option value="gemini">Gemini</option><option value="local">{t('Resultados internos', 'Internal results')}</option>
        </select>
      </div>
      <p>{mode === 'gemini' ? t('Gemini recibe el texto de la consulta, no los registros internos. No incluyas datos sensibles.', 'Gemini receives the query text, not internal records. Do not include sensitive data.') : t('Consulta datasets y métricas registrados sin enviar el texto a Gemini.', 'Query registered datasets and metrics without sending the text to Gemini.')}</p>
      <div className="assistant-history" aria-live="polite">
        {!history.length && <p>{t('Prueba «Modo oscuro» o «Cambia a inglés».', 'Try “Dark mode” or “Switch to Spanish”.')}</p>}
        {history.map(({ question: text, reply }, index) => <div className="assistant-exchange" key={index}>
          <div className="assistant-question">{text}</div>
          <div className="assistant-answer"><span className="assistant-answer-icon"><Sprout size={17} /></span><div>
            <p>{reply.action ? t('Preferencia aplicada.', 'Preference applied.') : reply.answer}</p>
            {reply.mode === 'gemini' && <small>{t('Respuesta generada por Gemini; no verifica resultados internos.', 'Generated by Gemini; it does not verify internal results.')}</small>}
            {reply.sources.length > 0 && <small>{t('Fuentes', 'Sources')}: {reply.sources.join(', ')}</small>}
            {reply.answer && window.speechSynthesis && <button type="button" className="button button-outline" onClick={() => speak(reply.answer)}>{t('Reproducir respuesta', 'Read answer aloud')}</button>}
          </div></div>
        </div>)}
      </div>
      <form className="assistant-form" onSubmit={submit}>
        <input aria-label={t('Mensaje al asistente', 'Message to the assistant')} value={draft || question} onChange={event => setQuestion(event.target.value)} maxLength={500} readOnly={Boolean(draft)} disabled={mutation.isPending || transcribing} />
        <button type="submit" className="button button-primary" disabled={mutation.isPending || question.trim().length < 3}>{mutation.isPending ? t('Consultando…', 'Working…') : t('Consultar', 'Ask')} <ArrowRight size={16} /></button>
        <button type="button" className="button button-outline" onClick={toggleMicrophone} disabled={!canSpeak || transcribing || (cloudVoice && voice === 'starting')} aria-pressed={voice !== 'idle'} aria-keyshortcuts="Alt+Shift+M">{voice !== 'idle' ? t('Detener micrófono', 'Stop microphone') : t('Activar micrófono', 'Enable microphone')}</button>
      </form>
      {!cloudVoice && canSpeak && <p role="status">{voice === 'starting' ? t('Solicitando acceso al micrófono…', 'Requesting microphone access…') : voice === 'listening' ? t('Micrófono activo. Se envía cada frase reconocida cuando el asistente está libre.', 'Microphone on. Recognized phrases are sent when the assistant is idle.') : t('Micrófono apagado. Atajo: Alt + Mayús + M.', 'Microphone off. Shortcut: Alt + Shift + M.')}</p>}
      {cloudVoice && canSpeak && <p role="status">{transcribing ? t('Terminando de transcribir…', 'Finishing transcription…') : voice === 'listening' ? t('Grabando. El texto aparece a medida que Gemini lo reconoce; una pausa envía el mensaje.', 'Recording. Text appears as Gemini recognizes it; a pause sends the message.') : t('Sin descargas: al activar el micrófono, el audio se envía a Gemini para transcribirlo.', 'No downloads: enabling the microphone sends the audio to Gemini for transcription.')}</p>}
      {!canSpeak && <p>{t('El dictado no está disponible en este navegador. Puedes escribir.', 'Dictation is unavailable in this browser. You can still type.')}</p>}
      {voiceMessage && <p role="alert">{voiceMessage}</p>}
      {mutation.error && <p role="alert">{mutation.error.message === 'not_configured' ? t('Gemini no está configurado.', 'Gemini is not configured.') : t('No se pudo completar la consulta. Inténtalo de nuevo.', 'The query could not be completed. Try again.')}</p>}
    </section><aside className="assistant-aside"><span><BookOpen size={20} /></span><h2>{t('Respuestas verificables', 'Verifiable answers')}</h2><p>{t('Usa Resultados internos para consultar los registros de la plataforma y ver sus fuentes.', 'Use Internal results to query platform records and see their sources.')}</p></aside></div>
  </>
}
