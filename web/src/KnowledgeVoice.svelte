<script>
  import { onDestroy, tick } from "svelte";
  import { post } from "./api.js";

  let { company, token, lang, available, text, disabled, onTranscript } = $props();
  const labels = {
    fr: {
      dictate: "Dicter", stop: "Arrêter la dictée", listen: "Écouter la réponse", recording: "Enregistrement en cours",
      working: "Transcription en cours", loading: "Synthèse audio en cours", audio: "Réponse audio",
      empty: "Aucune parole reconnue.", failure: "Le microphone ou la transcription locale est indisponible.",
      playbackFailure: "La synthèse Pocket TTS est indisponible.",
      browser: "La dictée requiert un navigateur compatible et l’accès au microphone.",
    },
    en: {
      dictate: "Dictate", stop: "Stop dictation", listen: "Listen to the answer", recording: "Recording",
      working: "Transcribing", loading: "Generating audio", audio: "Audio answer",
      empty: "No speech recognized.", failure: "The microphone or local transcription is unavailable.",
      playbackFailure: "Pocket TTS synthesis is unavailable.",
      browser: "Dictation requires a compatible browser and microphone access.",
    },
  };
  let copy = $derived(labels[lang] || labels.en);
  let microphone = $derived(available?.dictation && navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined");
  let phase = $state("");
  let speaking = $state(false);
  let voiceError = $state("");
  let audioUrl = $state("");
  let spokenText = $state("");
  let spokenLanguage = $state("");
  let audioReady = $derived(audioUrl && spokenText === text && spokenLanguage === lang);
  let canListen = $derived(available?.speech && text && !audioReady);
  let player = $state.raw(null);
  let session;
  let recordingTimer;
  const lifetime = new AbortController();

  function release() {
    clearTimeout(recordingTimer);
    if (session?.state === "recording") session.stop();
    session?.stream.getTracks().forEach(track => track.stop());
  }

  onDestroy(() => {
    lifetime.abort();
    release();
    if (audioUrl) URL.revokeObjectURL(audioUrl);
  });

  function encodeWav(samples) {
    const data = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(data);
    const tag = (offset, label) => [...label].forEach((letter, i) => view.setUint8(offset + i, letter.charCodeAt(0)));
    tag(0, "RIFF");
    view.setUint32(4, data.byteLength - 8, true);
    tag(8, "WAVE");
    tag(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, 16000, true);
    view.setUint32(28, 32000, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    tag(36, "data");
    view.setUint32(40, samples.length * 2, true);
    samples.forEach((value, i) => {
      view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, value)) * 32767, true);
    });
    return new Blob([data], { type: "audio/wav" });
  }

  async function recordingPayload(chunks, type) {
    const blob = new Blob(chunks, { type });
    const context = new AudioContext();
    try {
      const source = await context.decodeAudioData(await blob.arrayBuffer());
      const offline = new OfflineAudioContext(1, Math.max(1, Math.min(240000, Math.floor(source.duration * 16000))), 16000);
      const buffer = offline.createBufferSource();
      buffer.buffer = source;
      buffer.connect(offline.destination);
      buffer.start();
      const samples = (await offline.startRendering()).getChannelData(0);
      return await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",", 2)[1]);
        reader.onerror = reject;
        reader.readAsDataURL(encodeWav(samples));
      });
    } finally {
      await context.close();
    }
  }

  async function dictated(chunks, type, scope, credential, language) {
    release();
    session = null;
    if (lifetime.signal.aborted) return;
    phase = "transcribing";
    try {
      const recording = await recordingPayload(chunks, type);
      if (lifetime.signal.aborted) return;
      const response = await post("/api/v1/knowledge/dictation", { company: scope, lang: language, recording },
        { token: credential, signal: lifetime.signal });
      if (response.transcript) onTranscript(response.transcript);
      else voiceError = copy.empty;
    } catch {
      if (!lifetime.signal.aborted) voiceError = copy.failure;
    } finally {
      phase = "";
    }
  }

  async function start() {
    if (phase || disabled) return;
    const scope = company, credential = token, language = lang;
    phase = "requesting";
    voiceError = "";
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (lifetime.signal.aborted) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const recorder = new MediaRecorder(stream);
      const chunks = [];
      session = recorder;
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      recorder.onstop = () => void dictated(chunks, recorder.mimeType, scope, credential, language);
      recorder.start();
      phase = "recording";
      recordingTimer = setTimeout(release, 14700);
    } catch {
      stream?.getTracks().forEach(track => track.stop());
      phase = "";
      if (!lifetime.signal.aborted) voiceError = copy.failure;
    }
  }

  async function listen() {
    if (speaking || !text || disabled) return;
    const requested = text, language = lang;
    speaking = true;
    voiceError = "";
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    audioUrl = "";
    try {
      const audio = await post("/api/v1/knowledge/speech", { company, lang: language, text: requested },
        { token, binary: true, signal: lifetime.signal });
      if (lifetime.signal.aborted || requested !== text || language !== lang) return;
      audioUrl = URL.createObjectURL(audio);
      spokenText = requested;
      spokenLanguage = language;
      await tick();
      try { await player?.play(); } catch { /* The player stays available when autoplay is blocked. */ }
    } catch {
      if (!lifetime.signal.aborted) voiceError = copy.playbackFailure;
    } finally {
      speaking = false;
    }
  }
</script>

{#if available}
  {#if microphone || canListen || speaking || available.dictation}
  <div class="voice">
    {#if microphone}
      {#if phase === "recording"}
        <button class="recording" type="button" onclick={release}>{copy.stop}</button>
      {:else}
        <button type="button" onclick={start} disabled={disabled || !!phase}>{copy.dictate}</button>
      {/if}
    {/if}
    {#if canListen}
      <button type="button" onclick={listen} disabled={disabled || speaking}>{copy.listen}</button>
    {/if}
    <span role="status">{phase === "recording" ? copy.recording : phase === "transcribing" ? copy.working : speaking ? copy.loading : ""}</span>
    {#if available.dictation && !microphone}<small>{copy.browser}</small>{/if}
  </div>
  {/if}
  {#if audioReady}
    <audio bind:this={player} controls src={audioUrl} aria-label={copy.audio}></audio>
  {/if}
  {#if voiceError}<p class="banner danger" role="alert">{voiceError}</p>{/if}
{/if}

<style>
  .voice { display: flex; flex-wrap: wrap; align-items: center; gap: .55rem; min-width: 0; }
  .voice:empty { display: none; }
  .voice button { width: auto; min-height: 2.75rem; }
  .voice span:empty { position: absolute; }
  .recording { border-color: var(--danger); background: var(--danger-soft); }
  small { color: var(--muted); }
  audio { display: block; width: min(100%, 28rem); }
</style>
