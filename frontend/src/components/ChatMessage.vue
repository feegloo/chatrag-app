<template>
  <div
    class="message-row"
    :class="[msg.role, { 'search-hit': searchHighlighted, 'is-disabled': msg.disabled }]"
    :data-message-id="msg.id || ''"
  >
    <div class="message" :class="[msg.role, { 'welcome-message': isWelcome, 'is-editing': editing }]">
      <strong>{{ senderLabel }}</strong>

      <!-- Assistant actions and permission-controlled message editing. -->
      <div v-if="(msg.role === 'assistant' && msg.content) || editable || editing" class="msg-actions">
        <template v-if="msg.role === 'assistant' && !editing">
          <AppButton
            v-if="showVisibility"
            class="msg-action-btn conversation-visibility"
            role="switch"
            :aria-checked="isPublic"
            aria-label="Public conversation"
            :title="canChangeVisibility ? (isPublic ? 'Anyone with the token link can read and reply' : 'Private conversation') : 'Only the author can change visibility'"
            :disabled="!canChangeVisibility || visibilityBusy"
            @click="$emit('toggle-visibility')"
          >
            {{ isPublic ? '🌐 Public' : '🔒 Private' }}
          </AppButton>
          <AppButton
            v-if="isFirstMessage && c4Ready"
            class="msg-action-btn"
            :title="mindMapLabel"
            @click="$emit('show-c4')"
          >
            💡 {{ mindMapLabel }}
          </AppButton>
          <AppButton
            v-if="isFirstMessage && wikiReady"
            class="msg-action-btn"
            title="View Knowledge Wiki"
            @click="$emit('show-wiki')"
          >
            🗺️ Wiki
          </AppButton>

          <a
            :href="shareUrl"
            class="msg-action-btn"
            :title="shareCopied ? shareCopiedLabel : shareTitleLabel"
            style="text-decoration: none;"
            @click.prevent="shareMessage"
          >
            <svg
              v-if="!shareCopied"
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <path d="M8 12H5a2 2 0 0 0-2 2v5a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5a2 2 0 0 0-2-2h-3" />
              <polyline points="12 3 12 15" />
              <polyline points="8 7 12 3 16 7" />
            </svg>
            <svg
              v-else
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <polyline points="20 6 9 17 4 12" />
            </svg>
            {{ shareCopied ? shareCopiedLabel : shareLabel }}
          </a>
          <AppButton
            v-if="canDownloadPdf"
            class="msg-action-btn"
            title="Download PDF"
            @click="downloadMessagePdf"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            PDF
          </AppButton>
          <input
            ref="uploadInput"
            type="file"
            multiple
            style="display: none"
            @change="onUploadFilesChange"
          />
        </template>
        <AppButton v-if="manageable && !editing" class="msg-action-btn message-state-button" :title="msg.disabled ? 'Enable' : 'Disable'" :aria-label="msg.disabled ? 'Enable' : 'Disable'" :aria-pressed="Boolean(msg.disabled)" :disabled="changingState || moving" @click="toggleDisabled">
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <template v-if="msg.disabled"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></template>
            <template v-else><path d="m3 3 18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.2A12 12 0 0 1 12 5c6.5 0 10 7 10 7a18 18 0 0 1-3 3.8M6.3 6.3A20 20 0 0 0 2 12s3.5 7 10 7a12 12 0 0 0 5.7-1.7" /></template>
          </svg>
          {{ msg.disabled ? 'Enable' : 'Disable' }}
        </AppButton>
        <template v-if="manageable && !editing && !isFixedMessage">
          <AppButton class="msg-action-btn message-move-up" title="Move up" aria-label="Move up" :disabled="!canMove('up') || moving || changingState" @click="moveMessage('up')">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5m-6 6 6-6 6 6" /></svg>
          </AppButton>
          <AppButton class="msg-action-btn message-move-down" title="Move down" aria-label="Move down" :disabled="!canMove('down') || moving || changingState" @click="moveMessage('down')">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14m-6-6 6 6 6-6" /></svg>
          </AppButton>
        </template>
        <AppButton
          v-if="editable || editing"
          class="msg-action-btn message-edit-button"
          :disabled="saving || (editing && (!draft.trim() || draft === originalContent))"
          :title="editing ? editLabels.save : editLabels.edit"
          @click="editing ? saveEdit() : startEdit()"
        >
          <span aria-hidden="true">{{ editing ? '✓' : '✎' }}</span>
          {{ saving ? editLabels.saving : editing ? editLabels.save : editLabels.edit }}
        </AppButton>
        <AppButton v-if="editing" class="msg-action-btn" :disabled="saving" @click="cancelEdit">
          {{ editLabels.cancel }}
        </AppButton>
      </div>

      <p v-if="actionError" class="message-action-error" role="alert">{{ actionError }}</p>
      <div v-if="editing" class="message-editor">
        <textarea
          ref="editorInput"
          v-model="draft"
          :aria-label="editLabels.edit"
          :disabled="saving"
          @keydown.esc.prevent="cancelEdit"
        />
        <p v-if="editError" class="message-edit-error" role="alert">{{ editError }}</p>
      </div>

      <!-- Generating: image-gen announcement + progressive partial image -->
      <div v-else-if="msg.role === 'assistant' && msg.generatingImage && !isWelcome">
        <Transition name="generated-image-fade" mode="out-in">
          <GeneratedImageFrame
            v-if="msg.generatingImage && msg.imagePartialDataUrl"
            :key="msg.imagePartialDataUrl"
            :src="msg.imagePartialDataUrl"
            class="image-morph-wrap image-morph image-morph-clickable"
            alt="Generating..."
            @load="onMorphFrameLoad"
            @click="openMorphModal"
          />
        </Transition>
        <div v-if="msg.generatingImage" class="image-generating-label">
          <TextFade :trigger="msg.imageAnnouncement || 'generic'" :disabled="noAnimation">
            <span v-if="msg.imageAnnouncement" style="display: block; text-align: center"
              >🎨 {{ msg.imageAnnouncement }}</span
            >
            <span v-else class="generating-image-please-wait"
              >🎨 Generating image, please wait...</span
            >
          </TextFade>
        </div>
        <div v-if="msg.generatingImage && msg.imageDetailedPrompt" class="image-prompt-detail">
          {{ msg.imageDetailedPrompt }}
        </div>
        <div class="typing-dots"><span></span><span></span><span></span></div>
      </div>

      <div
        v-else-if="msg.role === 'assistant' && imageSwapActive && !isWelcome"
        class="image-swap-wrap"
      >
        <div class="image-swap-shell" :style="imageSwapStyle">
          <Transition name="generated-image-fade">
            <GeneratedImageFrame
              v-if="imageSwapShowNew"
              :key="`swap-new-${imageSwapToSrc}`"
              :src="imageSwapToSrc"
              class="image-swap-image image-swap-new"
              alt="Generated image"
            />
          </Transition>
        </div>
      </div>

      <!-- Welcome message with files: 2-col on desktop, stacked on mobile -->
      <div v-else-if="welcomeHasFiles && msg.role === 'assistant'" class="welcome-two-col">
        <div class="welcome-left-col">
          <div class="message-content-wrap" :class="{ 'is-translating': isTranslating }">
            <TextFade :trigger="assistantFadeTrigger" :disabled="noAnimation">
              <MessageContent
                :content="renderedContent"
                :is-welcome="isWelcome"
                :message-id="msg.id"
                :conversation-name="conversationName"
                :file-name="fileName"
                :lang="lang"
                :citations="msg.citations"
                :animate="false"
                @select="$emit('select-question', $event)"
                @select-image-variant="(label, ref) => $emit('select-image-variant', label, ref)"
                @image-click="openImageModal"
                @citation-click="openCitation"
                @upload-trigger="$emit('trigger-upload')"
                @image-loaded="onImageLoad"
                @animated="$emit('message-animated')"
              />
            </TextFade>
          </div>
          <div
            v-if="isFirstMessage && canUpload && (selectedUploadFiles.length || uploadError)"
            class="welcome-upload-row"
          >
            <template v-if="selectedUploadFiles.length">
              <span v-for="file in selectedUploadFiles" :key="file.name" class="upload-file-name">
                {{ file.name }}
              </span>
              <span v-if="uploadingFiles" class="upload-file-status"><UploadingDots /></span>
            </template>
            <span v-if="uploadError" class="upload-error">{{ uploadError }}</span>
          </div>
        </div>
        <div class="welcome-right-col">
          <PreviewFiles
            :files="files ?? []"
            :conversation-id="effectiveStorageId"
            :get-url="getFileUrl"
            @open="openFilePreview"
          />
        </div>
      </div>

      <!-- Regular assistant content -->
      <template v-else-if="msg.role === 'assistant'">
        <div class="message-content-wrap" :class="{ 'is-translating': isTranslating }">
          <TextFade :trigger="assistantFadeTrigger" :disabled="noAnimation">
            <MessageContent
              :content="renderedContent"
              :is-welcome="isWelcome"
              :message-id="msg.id"
              :conversation-name="conversationName"
              :file-name="fileName"
              :lang="lang"
              :citations="msg.citations"
              :animate="false"
              @select="$emit('select-question', $event)"
              @select-image-variant="(label, ref) => $emit('select-image-variant', label, ref)"
              @image-click="openImageModal"
              @citation-click="openCitation"
              @upload-trigger="$emit('trigger-upload')"
              @image-loaded="onImageLoad"
              @animated="$emit('message-animated')"
            />
          </TextFade>
        </div>
        <div v-if="showTypingDots" class="typing-dots"><span></span><span></span><span></span></div>
      </template>

      <!-- User message -->
      <TextFade v-else :trigger="msg.content" :disabled="noAnimation">
        <span class="user-text" :class="{ 'is-translating': isTranslating }">
          <template v-if="appReady && !noAnimation">
            <template v-for="(tok, i) in userWordTokens" :key="i">
              <span
                v-if="tok.word"
                class="word-reveal"
                :style="{ animationDelay: tok.delay + 'ms' }"
                >{{ tok.word }}</span
              >
              <template v-else>{{ tok.ws }}</template>
            </template>
          </template>
          <template v-else>{{ msg.content }}</template>
        </span>
      </TextFade>

      <!-- Upload row fallback (no welcome files) -->
      <div
        v-if="
          isFirstMessage &&
          canUpload &&
          !welcomeHasFiles &&
          (selectedUploadFiles.length || uploadError)
        "
        class="welcome-upload-row"
      >
        <template v-if="selectedUploadFiles.length">
          <span v-for="file in selectedUploadFiles" :key="file.name" class="upload-file-name">
            {{ file.name }}
          </span>
          <span v-if="uploadingFiles" class="upload-file-status"><UploadingDots /></span>
        </template>
        <span v-if="uploadError" class="upload-error">{{ uploadError }}</span>
      </div>

      <!-- Image citations (clickable thumbnails) -->
      <div v-if="imageCitations.length" class="citation-images">
        <div
          v-for="(img, idx) in imageCitations"
          :key="idx"
          class="citation-image-thumb"
          @click="openImageModal(img.url, img.section || 'Image')"
        >
          <img :src="img.url" :alt="img.section || 'Image'" loading="lazy" @load="onImageLoad" />
          <span class="citation-image-label">{{ img.section || 'Image' }}</span>
        </div>
      </div>

      <!-- Thread reply indicator -->
      <div
        v-if="msg.threadReplyCount"
        class="thread-indicator"
        @click="$emit('view-threads', msg.id!)"
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        >
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
        <span class="thread-count">
          {{ msg.threadReplyCount }} {{ msg.threadReplyCount === 1 ? 'reply' : 'replies' }}
        </span>
      </div>

      <ImageModal
        :visible="modalOpen"
        :src="modalSrc"
        :alt="modalAlt"
        :title="modalTitle"
        :stretch="modalStretch"
        @close="modalOpen = false"
      />
      <SourcePreviewModal
        v-if="previewCitation"
        :visible="previewOpen"
        :citation="previewCitation"
        :conversation-id="effectiveStorageId"
        :is-owner="isOwner"
        @close="previewOpen = false"
      />
      <!-- File preview navigation: prev/next arrows overlay when a file-preview modal
           is open and there are 2+ uploaded files to navigate between.
           Placed inside the single root element to avoid a Fragment that uses comment
           node anchors (which lose their parentNode in some environments). -->
      <Teleport to="body">
        <template v-if="hasFilePreviewNav">
          <button
            type="button"
            class="file-nav-arrow file-nav-arrow--left"
            aria-label="Previous file"
            @click="navigateFilePreview(-1)"
          >
            <svg
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.5"
              stroke-linecap="round"
            >
              <polyline points="15 18 9 12 15 6" />
            </svg>
          </button>
          <button
            type="button"
            class="file-nav-arrow file-nav-arrow--right"
            aria-label="Next file"
            @click="navigateFilePreview(1)"
          >
            <svg
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.5"
              stroke-linecap="round"
            >
              <polyline points="9 18 15 12 9 6" />
            </svg>
          </button>
        </template>
      </Teleport>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * Single chat message bubble. Thin wrapper — delegates content rendering to
 * `chat/MessageContent.vue` (markdown + tokens + quiz/mermaid + click
 * delegation) and welcome-file previews to `chat/PreviewFiles.vue`. Owns
 * the modals (image lightbox, source preview) and the file-upload bridge
 * exposed to parents via `defineExpose`.
 *
 * Public API preserved from the previous 2234-line implementation so all
 * parent pages (ConversationPage, SharedMessagePage, HomePage) work
 * without modification.
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type { ChatMessage, ConversationStatus } from '../api'
import { setConversationResponseDisabled, moveConversationResponse, editConversationMessage, getStorageUrl } from '../api'
import { getUserId } from '../utils/fingerprint'
import { appReady } from '../composables/appReady'
import { homeLang } from '../i18n/homeLocale'
import AppButton from './AppButton.vue'
import TextFade from './TextFade.vue'
import ImageModal from './ImageModal.vue'
import SourcePreviewModal from './SourcePreviewModal.vue'
import UploadingDots from './UploadingDots.vue'
import MessageContent from './chat/MessageContent.vue'
import PreviewFiles from './chat/PreviewFiles.vue'
import GeneratedImageFrame from './chat/GeneratedImageFrame.vue'

const props = withDefaults(
  defineProps<{
    msg: ChatMessage
    allMessages?: ChatMessage[]
    asking: boolean
    conversationId: string
    storageConversationId?: string
    isWelcome?: boolean
    isFirstMessage?: boolean
    canUpload?: boolean
    files?: ConversationStatus['files']
    /** Reserved for future per-message visible-action overrides. The new
     *  MessageContent applies fixed limits per spec (welcome 3+2 / regular 2+1). */
    maxVisibleActions?: number
    conversationName?: string
    fileName?: string
    lang?: string
    isThread?: boolean
    noAnimation?: boolean
    /** When true, triggers the one-shot word-reveal animation for this message.
     *  Only set for newly-arrived messages; cleared by parent after animation. */
    animate?: boolean
    isTranslating?: boolean
    searchHighlighted?: boolean
    searchTerm?: string
    wikiReady?: boolean
    c4Ready?: boolean
    canEdit?: boolean
    isOwner?: boolean
    isPublic?: boolean
    showVisibility?: boolean
    canChangeVisibility?: boolean
    visibilityBusy?: boolean
  }>(),
  { maxVisibleActions: 2, isOwner: true },
)

const emit = defineEmits<{
  'select-question': [question: string]
  /** Fires when an action with a |ref: image file is clicked for image-to-image generation. */
  'select-image-variant': [label: string, refFileName: string]
  'upload-files': [files: File[]]
  'trigger-upload': []
  'view-threads': [messageId: string]
  /** Fired when an image inside the message bubble has loaded so parents
   *  can re-scroll to bottom. `success` is always true in the rewritten
   *  version since we no longer re-attempt failed image loads. */
  'image-revealed': [success: boolean]
  /** Fired once when the word-reveal animation has run so the parent can
   *  mark this message as animated and prevent replaying on re-mounts. */
  'message-animated': []
  'show-wiki': []
  'show-c4': []
  'toggle-visibility': []
  'message-state-changed': [result: { ids: string[]; disabled: boolean }]
  'message-moved': []
  'message-edited': [message: { id: string; content: string }]
}>()

const changingState = ref(false)
const moving = ref(false)
const actionError = ref('')
const manageable = computed(() => Boolean(props.canEdit && props.msg.role === 'assistant' && props.msg.id && !props.msg.isParentMessage &&
  !props.asking && !props.msg.generatingImage && !props.isTranslating))
const isFixedMessage = computed(() => props.msg.isIntroduction || props.isWelcome || props.isFirstMessage || Boolean(props.msg.uploadedFileNames?.length))
function canMove(direction: 'up' | 'down') {
  if (!manageable.value || isFixedMessage.value) return false
  const assistants = (props.allMessages || []).filter(message => message.role === 'assistant' && !message.isParentMessage && message.id)
  const index = assistants.findIndex(message => message.id === props.msg.id)
  const neighbourIndex = index + (direction === 'up' ? -1 : 1)
  const neighbour = assistants[neighbourIndex]
  return index >= 0 && Boolean(neighbour && !neighbour.isIntroduction && !neighbour.uploadedFileNames?.length &&
    !(neighbourIndex === 0 && !neighbour.promptMessageId))
}
async function toggleDisabled() {
  if (!manageable.value || changingState.value || moving.value) return
  changingState.value = true
  actionError.value = ''
  try {
    const result = await setConversationResponseDisabled(props.conversationId, props.msg.id!, !props.msg.disabled)
    emit('message-state-changed', result)
  } catch {
    actionError.value = homeLang.value === 'pl' ? 'Nie udało się zmienić stanu wiadomości. Spróbuj ponownie.' : 'Could not change the message state. Please try again.'
  } finally {
    changingState.value = false
  }
}
async function moveMessage(direction: 'up' | 'down') {
  if (!canMove(direction) || moving.value || changingState.value) return
  moving.value = true
  actionError.value = ''
  try {
    await moveConversationResponse(props.conversationId, props.msg.id!, direction)
    emit('message-moved')
  } catch {
    actionError.value = homeLang.value === 'pl' ? 'Nie udało się przesunąć wiadomości. Spróbuj ponownie.' : 'Could not move the message. Please try again.'
  } finally {
    moving.value = false
  }
}
const editing = ref(false)
const saving = ref(false)
const draft = ref('')
const originalContent = ref('')
const editError = ref('')
const editorInput = ref<HTMLTextAreaElement | null>(null)
const editable = computed(() => manageable.value && !props.msg.disabled && !changingState.value && !moving.value)
const editLabels = computed(() => homeLang.value === 'pl'
  ? { edit: 'Edytuj', save: 'Zapisz', saving: 'Zapisywanie…', cancel: 'Anuluj',
      error: 'Nie udało się zapisać. Spróbuj ponownie.', denied: 'Nie masz uprawnień do edycji.',
      conflict: 'Wiadomość została zmieniona. Skopiuj swoje poprawki i odśwież konwersację.' }
  : { edit: 'Edit', save: 'Save', saving: 'Saving…', cancel: 'Cancel',
      error: 'Could not save. Please try again.', denied: 'You do not have permission to edit.',
      conflict: 'This message has changed. Copy your edits and reload the conversation.' })

async function startEdit() {
  if (!editable.value) return
  originalContent.value = props.msg.content
  draft.value = props.msg.content
  editError.value = ''
  editing.value = true
  await nextTick()
  editorInput.value?.focus()
}
function cancelEdit() {
  if (saving.value) return
  editing.value = false
  editError.value = ''
}
async function saveEdit() {
  if (!editable.value || saving.value || !draft.value.trim() || draft.value === originalContent.value) return
  saving.value = true
  editError.value = ''
  try {
    const message = await editConversationMessage(props.conversationId, props.msg.id!, draft.value, originalContent.value)
    emit('message-edited', message)
    editing.value = false
  } catch (error) {
    const status = (error as { response?: { status?: number } }).response?.status
    editError.value = status === 409 ? editLabels.value.conflict
      : status === 403 ? editLabels.value.denied : editLabels.value.error
  } finally {
    saving.value = false
  }
}

// Use storageConversationId for file URLs (threads point to parent's storage).
const effectiveStorageId = computed(() => props.storageConversationId || props.conversationId)

// Blur intensity for the progressive "morphing" image. Decreases as later
// partial frames arrive so the image visually sharpens into the final
// render. Values picked to roughly match ChatGPT's visible diffusion effect.
// const partialBlurPx = computed(() => {
//   const idx = props.msg.imagePartialIndex ?? 0
//   if (idx <= 0) return 14
//   if (idx === 1) return 6
//   return 2
// })

const MORPH_SWAP_HOLD_MS = 260
const MORPH_SWAP_FAILSAFE_MS = 1800
const lastMorphSrc = ref('')
const lastMorphSize = ref<{ width: number; height: number } | null>(null)
const pendingMorphSwap = ref(false)
const imageSwapActive = ref(false)
const imageSwapShowOld = ref(false)
const imageSwapShowNew = ref(false)
const imageSwapFromSrc = ref('')
const imageSwapToSrc = ref('')
let morphSwapHoldTimer: ReturnType<typeof setTimeout> | null = null
let morphSwapFailsafeTimer: ReturnType<typeof setTimeout> | null = null
let imageSwapRunId = 0

const finalGeneratedImageUrl = computed(() => {
  const content = props.msg.content || ''
  const match = content.match(/!\[[^\]]*\]\(([^)]+)\)/)
  if (!match) return ''
  const target = match[1].trim()
  if (target.startsWith('<')) {
    const end = target.indexOf('>')
    return end > 1 ? target.slice(1, end) : ''
  }
  return target.split(/\s+/)[0] || ''
})

// Strip the hidden [mindmap]...[/mindmap] section from welcome message content before rendering.
// The [mindmap] block is embedded by the LLM so the frontend can extract it for
// the "Mapa Myśli" modal without a separate API call. It must never appear in chat.
// Also handles the translated Polish variant [mapa myśli]...[/mapa myśli] as a fallback.
const MINDMAP_BLOCK_RE = /\[(?:mindmap|mapa myśli)\][\s\S]*?\[\/(?:mindmap|mapa myśli)\]/g
const renderedContent = computed(() =>
  props.isWelcome
    ? (props.msg.content || '').replace(MINDMAP_BLOCK_RE, '').trim()
    : props.msg.content || '',
)

const finalGeneratedImageTitle = computed(() => {
  const content = props.msg.content || ''
  const altMatch = content.match(/!\[([^\]]*)\]\(([^)]+)\)/)
  const markdownAlt = altMatch?.[1]?.trim() || ''
  if (markdownAlt) return markdownAlt
  if (props.msg.imageTitle?.trim()) return props.msg.imageTitle.trim()
  const announcementTitle = (props.msg.imageAnnouncement || '')
    .replace(/^Generating:\s*/i, '')
    .trim()
  return announcementTitle
})

const imageSwapStyle = computed(() => {
  const size = lastMorphSize.value
  if (!size) return undefined
  return {
    width: `${size.width}px`,
    height: `${size.height}px`,
  }
})

function clearMorphSwapTimers() {
  if (morphSwapHoldTimer) {
    clearTimeout(morphSwapHoldTimer)
    morphSwapHoldTimer = null
  }
  if (morphSwapFailsafeTimer) {
    clearTimeout(morphSwapFailsafeTimer)
    morphSwapFailsafeTimer = null
  }
}

function resetMorphSnapshot() {
  lastMorphSrc.value = ''
  lastMorphSize.value = null
}

function finishImageSwap() {
  clearMorphSwapTimers()
  imageSwapActive.value = false
  imageSwapShowOld.value = false
  imageSwapShowNew.value = false
  imageSwapFromSrc.value = ''
  imageSwapToSrc.value = ''
  imageSwapRunId += 1
}

function preloadImage(src: string) {
  return new Promise<void>((resolve, reject) => {
    const img = new window.Image()
    img.onload = () => resolve()
    img.onerror = () => reject(new Error('failed to preload swap target'))
    img.src = src
  })
}

async function startImageSwap(fromSrc: string, toSrc: string) {
  imageSwapRunId += 1
  const runId = imageSwapRunId
  clearMorphSwapTimers()
  imageSwapFromSrc.value = fromSrc
  imageSwapToSrc.value = toSrc
  imageSwapShowOld.value = true
  imageSwapShowNew.value = false
  imageSwapActive.value = true
  morphSwapFailsafeTimer = setTimeout(finishImageSwap, MORPH_SWAP_FAILSAFE_MS)

  try {
    await preloadImage(toSrc)
    if (!imageSwapActive.value || imageSwapRunId !== runId) return
    imageSwapShowNew.value = true
    imageSwapShowOld.value = false
    morphSwapHoldTimer = setTimeout(finishImageSwap, MORPH_SWAP_HOLD_MS)
  } catch {
    if (!imageSwapActive.value || imageSwapRunId !== runId) return
    finishImageSwap()
  }
}

function onMorphFrameLoad(event: Event) {
  const el = event.target as HTMLImageElement
  if (el.currentSrc) {
    lastMorphSrc.value = el.currentSrc
  }
  const rect = el.getBoundingClientRect()
  if (rect.width > 0 && rect.height > 0) {
    lastMorphSize.value = {
      width: Math.round(rect.width),
      height: Math.round(rect.height),
    }
  }
}

function maybeStartMorphSwap() {
  if (!pendingMorphSwap.value || props.msg.generatingImage) return
  if (!lastMorphSrc.value || !finalGeneratedImageUrl.value) return
  pendingMorphSwap.value = false
  startImageSwap(lastMorphSrc.value, finalGeneratedImageUrl.value)
}

watch(
  () => props.msg.imagePartialDataUrl,
  (src) => {
    if (!src) return
    lastMorphSrc.value = src
  },
)

watch(
  () => props.msg.generatingImage,
  (isGenerating, wasGenerating) => {
    if (isGenerating) {
      pendingMorphSwap.value = false
      finishImageSwap()
      // Start each generation with a clean snapshot so a previous message
      // cannot accidentally drive a swap when this run has no partial frame.
      resetMorphSnapshot()
      return
    }
    if (wasGenerating && lastMorphSrc.value) {
      pendingMorphSwap.value = true
      maybeStartMorphSwap()
      return
    }

    // No partial image was ever observed for this generation.
    // Fall through to normal final-image rendering with no swap stage.
    pendingMorphSwap.value = false
    finishImageSwap()
  },
  { flush: 'post' },
)

watch(finalGeneratedImageUrl, () => {
  maybeStartMorphSwap()
})

onBeforeUnmount(() => {
  clearMorphSwapTimers()
  document.removeEventListener('keydown', onFileNavKeyDown)
})

const senderLabel = computed(() => {
  if (props.msg.role === 'assistant') return 'Assistant'
  if (props.isThread && props.msg.userId) {
    const myId = getUserId()
    if (myId !== null && props.msg.userId === myId) return 'You'
    return `user${props.msg.userId}`
  }
  return 'You'
})

// Button labels for UI chrome (Mind Map, Share) follow the home-page language setting.
const isEnUI = computed(() => homeLang.value === 'en')
const mindMapLabel = computed(() => isEnUI.value ? 'Mind Map' : 'Mapa Myśli')
const shareLabel = computed(() => isEnUI.value ? 'Share' : 'Udostępnij')
const shareCopiedLabel = computed(() => isEnUI.value ? 'Link copied!' : 'Skopiowano link!')
const shareTitleLabel = computed(() =>
  isEnUI.value ? 'Share this answer' : 'Udostępnij tę odpowiedź'
)
// --- TextFade trigger for assistant messages ------------------------------
// During streaming the message has no id yet. Using `msg.content` as the
// key would remount MessageContent on every streamed token, causing
// animation chaos and UI jank. A stable `'streaming'` key prevents those
// remounts; when streaming completes and `msg.id` is set the key switches
// to the full content, triggering exactly one remount + transition.
// Subsequent content changes (translations) are then keyed on content so
// the fade transition plays correctly.
const assistantFadeTrigger = computed(() => (props.msg.id ? props.msg.content : 'streaming'))

const showTypingDots = computed(() => {
  if (props.msg.role !== 'assistant' || props.isWelcome) return false
  if (props.asking && !props.msg.id) return true
  if (props.msg.generatingImage) return true
  return !(props.msg.content ?? '').trim()
})

// --- Word-reveal staggering for user message ------------------------------
// User text is plain (no markdown) so we split up-front in the template
// instead of walking the DOM like we do for assistant content. Delay is
// clamped so pasting a wall of text still finishes inside ~2 s.
const USER_REVEAL_MAX_MS = 500
type UserWordToken =
  | { word: string; ws?: undefined; delay: number }
  | { ws: string; word?: undefined; delay?: undefined }
const userWordTokens = computed<UserWordToken[]>(() => {
  if (props.msg.role !== 'user') return []
  const parts = (props.msg.content ?? '').split(/(\s+)/).filter(Boolean)
  const words = parts.filter((p) => !/^\s+$/.test(p)).length
  if (!words) return []
  // Same sqrt easing as wordReveal.ts: slow start → accelerating reveal.
  const easedDelay = (i: number) =>
    words <= 1 ? 0 : Math.round(USER_REVEAL_MAX_MS * Math.sqrt(i / (words - 1)))
  let i = 0
  return parts.map((p) => (/^\s+$/.test(p) ? { ws: p } : { word: p, delay: easedDelay(i++) }))
})

// --- Upload-more-files state ----------------------------------------------
const uploadInput = ref<HTMLInputElement | null>(null)
const selectedUploadFiles = ref<File[]>([])
const uploadingFiles = ref(false)
const uploadError = ref('')

const welcomeHasFiles = computed(() => props.isWelcome && (props.files?.length ?? 0) > 0)

function onUploadFilesChange(event: Event) {
  const target = event.target as HTMLInputElement
  const allFiles = Array.from(target.files || [])
  const videoFiles = allFiles.filter((f) => f.type.startsWith('video/'))
  const validFiles = allFiles.filter((f) => !f.type.startsWith('video/'))
  uploadError.value = videoFiles.length ? 'Video files are not supported.' : ''
  selectedUploadFiles.value = validFiles
  if (validFiles.length) emit('upload-files', validFiles)
}

function triggerUpload() {
  uploadInput.value?.click()
}

function resetUploadState(error?: string) {
  selectedUploadFiles.value = []
  uploadingFiles.value = false
  uploadError.value = error || ''
  if (uploadInput.value) uploadInput.value.value = ''
}

function setUploading(val: boolean) {
  uploadingFiles.value = val
}

defineExpose({ resetUploadState, setUploading, triggerUpload })

// --- Share + PDF ----------------------------------------------------------
const shareCopied = ref(false)
const shareUrl = computed(() =>
  props.msg.id
    ? `${window.location.origin}/m/${props.msg.id}`
    : `${window.location.origin}/c/${props.conversationId}`,
)
let shareCopiedTimer: ReturnType<typeof setTimeout> | null = null

async function shareMessage() {
  const url = shareUrl.value
  let success = false

  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(url)
      success = true
    } catch {
      // fall through to execCommand fallback
    }
  }

  if (!success) {
    // Fallback for mobile Safari and browsers without Clipboard API
    const el = document.createElement('textarea')
    el.value = url
    el.style.cssText = 'position:fixed;top:0;left:0;opacity:0;'
    document.body.appendChild(el)
    el.focus()
    el.select()
    try {
      success = document.execCommand('copy')
    } catch {
      // ignore
    }
    document.body.removeChild(el)
  }

  if (success) {
    if (shareCopiedTimer !== null) clearTimeout(shareCopiedTimer)
    shareCopied.value = true
    shareCopiedTimer = setTimeout(() => {
      shareCopied.value = false
      shareCopiedTimer = null
    }, 2000)
  } else {
    // Both clipboard paths failed — open the URL so the user can copy it manually
    window.open(url, '_blank', 'noopener,noreferrer')
  }
}

const canDownloadPdf = computed(
  () => props.msg.role === 'assistant' && !!props.msg.content,
)

async function downloadMessagePdf() {
  const title = props.conversationName || 'chatrag'
  try {
    const { printContentAsPdf, printConversationAsPdf } = await import('../utils/printPdf')

    // Welcome-message PDF exports the full conversation: user questions paired
    // with assistant answers, each pair on its own page.
    if (props.isWelcome) {
      const allMsgs = (props.allMessages || []).filter((m) => !!m.content?.trim())
      if (allMsgs.length > 0) {
        await printConversationAsPdf(allMsgs, title, {
          conversationId: effectiveStorageId.value,
        })
        return
      }
    }

    await printContentAsPdf(props.msg.content, title, { conversationId: effectiveStorageId.value })
  } catch (err) {
    console.error('PDF generation failed:', err)
    alert('PDF generation failed. Please reload the page and try again.')
  }
}

// --- Modals ---------------------------------------------------------------
const modalOpen = ref(false)
const modalSrc = ref('')
const modalAlt = ref('')
const modalTitle = ref('')
const modalStretch = ref(false)
// True when modal was opened by clicking the morph/partial image. While set,
// the modal src tracks new partials and the final generated image live.
const morphModalActive = ref(false)

function openImageModal(src: string, alt: string, stretch = false) {
  modalSrc.value = src
  modalAlt.value = alt
  modalTitle.value = alt
  modalStretch.value = stretch
  morphModalActive.value = false
  modalOpen.value = true
}

function openMorphModal() {
  const src = props.msg.imagePartialDataUrl || lastMorphSrc.value
  if (!src) return
  modalSrc.value = src
  modalAlt.value = finalGeneratedImageTitle.value || props.msg.imageAnnouncement || 'Generating...'
  modalTitle.value = finalGeneratedImageTitle.value || props.msg.imageAnnouncement || ''
  morphModalActive.value = true
  modalOpen.value = true
}

// Keep modal src in sync as new morph partials arrive
watch(
  () => props.msg.imagePartialDataUrl,
  (newSrc) => {
    if (newSrc && morphModalActive.value && modalOpen.value) {
      modalSrc.value = newSrc
    }
  },
)

// Advance modal to the final generated image when ready
watch(finalGeneratedImageUrl, (newUrl) => {
  if (newUrl && morphModalActive.value && modalOpen.value) {
    modalSrc.value = newUrl
    modalAlt.value = finalGeneratedImageTitle.value || 'Generated image'
    modalTitle.value = finalGeneratedImageTitle.value
    morphModalActive.value = false
  }
})

watch(modalOpen, (open) => {
  if (!open) morphModalActive.value = false
})

const previewOpen = ref(false)
const previewCitation = ref<NonNullable<ChatMessage['citations']>[number]>()

const RASTER_EXTENSIONS = new Set(['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.tiff', '.tif', '.heic', '.avif'])
function isRasterImage(fileName: string) {
  const lower = fileName.toLowerCase()
  return [...RASTER_EXTENSIONS].some((ext) => lower.endsWith(ext))
}

function openCitation(idx: number) {
  const globalN = idx + 1
  // Prefer lookup by citationNumber (set for messages after global-numbering was introduced);
  // fall back to array-index for older messages that lack citationNumber.
  const citation =
    props.msg.citations?.find((c) => c.citationNumber === globalN) ??
    props.msg.citations?.[idx]
  if (citation) {
    // Raster images open in ImageModal for a consistent fullscreen preview experience
    if (isRasterImage(citation.fileName)) {
      openImageModal(
        getStorageUrl(effectiveStorageId.value, citation.fileName),
        citation.fileName.replace(/\.[^.]+$/, ''),
      )
      return
    }
    previewCitation.value = citation
    previewOpen.value = true
    return
  }
  // Welcome messages store citations as { _uploadedFileNames } on the backend,
  // so the citations array is empty. Fall back to opening the Nth file (1-based
  // source index) from the files associated with this message.
  const file = props.files?.[idx]
  if (file) {
    // openFilePreview sets filePreviewIndex so the nav arrows activate.
    openFilePreview(file)
  }
}

// --- Image citations (clickable thumbnails row) ---------------------------
type CitationEntry = NonNullable<ChatMessage['citations']>[number]
type ImageCitationInfo = { url: string; section?: string; imageName: string }

const imageCitations = computed<ImageCitationInfo[]>(() => {
  if (!props.msg.citations) return []

  // Collect imageNames already displayed in earlier messages to avoid repetition
  const shownBefore = new Set<string>()
  if (props.allMessages) {
    const currentIdx = props.allMessages.findIndex(
      (m) => (m.id && props.msg.id ? m.id === props.msg.id : m === props.msg),
    )
    const preceding = currentIdx > 0 ? props.allMessages.slice(0, currentIdx) : []
    for (const prev of preceding) {
      if (prev.role === 'assistant' && prev.citations) {
        for (const c of prev.citations) {
          if ((c as CitationEntry & { imageName?: string }).imageName) {
            shownBefore.add((c as CitationEntry & { imageName: string }).imageName)
          }
        }
      }
    }
  }

  return props.msg.citations
    .filter(
      (c): c is CitationEntry & { imageName: string } =>
        !!c.imageName && !shownBefore.has(c.imageName),
    )
    .map((c) => ({
      url: getStorageUrl(effectiveStorageId.value, c.imageName),
      section: c.section,
      imageName: c.imageName,
    }))
})

function onImageLoad() {
  emit('image-revealed', true)
}

// --- Welcome file previews (PreviewFiles helpers) -------------------------
type FileInfo = NonNullable<ConversationStatus['files']>[number]

function getFileUrl(file: FileInfo) {
  return getStorageUrl(effectiveStorageId.value, file.originalName)
}

// --- File preview modal navigation ----------------------------------------
// Tracks which file in the uploaded-files list is currently shown in a modal,
// so prev/next arrows can cycle through all files.
const filePreviewIndex = ref(-1)
const filePreviewFiles = computed(() => props.files ?? [])

const hasFilePreviewNav = computed(
  () =>
    filePreviewIndex.value >= 0 &&
    filePreviewFiles.value.length > 1 &&
    (modalOpen.value || previewOpen.value),
)

// Reset navigation state when both modals are closed.
watch([modalOpen, previewOpen], ([mo, po]) => {
  if (!mo && !po) filePreviewIndex.value = -1
})

// Keyboard navigation: left/right arrows while a file-preview nav is active.
function onFileNavKeyDown(e: KeyboardEvent) {
  if (e.key === 'ArrowLeft') { e.preventDefault(); navigateFilePreview(-1) }
  else if (e.key === 'ArrowRight') { e.preventDefault(); navigateFilePreview(1) }
}

watch(hasFilePreviewNav, (active) => {
  // Always remove first to prevent duplicate listeners if the computed re-triggers.
  document.removeEventListener('keydown', onFileNavKeyDown)
  if (active) document.addEventListener('keydown', onFileNavKeyDown)
})

function openFileInModal(file: FileInfo) {
  // Detect SVG by extension first so that files with a missing or incorrect
  // MIME type (e.g. application/octet-stream from older uploads) still open
  // in ImageModal with stretch=true rather than falling through to SourcePreviewModal.
  const isSvg =
    file.mimeType === 'image/svg+xml' || file.originalName.toLowerCase().endsWith('.svg')
  if (isSvg || file.mimeType?.startsWith('image/')) {
    openImageModal(getFileUrl(file), file.originalName, isSvg)
    return
  }
  previewCitation.value = {
    fileName: file.originalName,
    chunkId: '',
    text: '',
    page: 1,
  }
  previewOpen.value = true
}

// Clicking a welcome-message file preview opens ImageModal for images,
// SourcePreviewModal for PDFs and other file types.
function openFilePreview(file: FileInfo) {
  filePreviewIndex.value = filePreviewFiles.value.indexOf(file)
  openFileInModal(file)
}

function navigateFilePreview(delta: number) {
  const total = filePreviewFiles.value.length
  if (total < 2 || filePreviewIndex.value < 0) return
  const newIdx = (filePreviewIndex.value + delta + total) % total
  const file = filePreviewFiles.value[newIdx]
  if (!file) return
  filePreviewIndex.value = newIdx
  const isSvg =
    file.mimeType === 'image/svg+xml' || file.originalName.toLowerCase().endsWith('.svg')
  const nextIsImage = isSvg || !!file.mimeType?.startsWith('image/')
  // Close only the opposing modal type; same-type navigation updates in place.
  if (nextIsImage) previewOpen.value = false
  else modalOpen.value = false
  openFileInModal(file)
}
</script>

<style scoped>
.message-row.is-disabled .message { opacity: 0.55; filter: grayscale(1); }
.message-row.is-disabled .msg-actions { opacity: 1; }
.message-action-error { color: #fbbf24; }

/* The message is a flex item whose normal width is determined by its content.
   A textarea alone has a small intrinsic width, so expand its bubble explicitly. */
.message.is-editing {
  width: 100%;
  box-sizing: border-box;
}
.message-editor {
  width: 100%;
  min-width: 0;
  margin-top: 40px;
}
.message-editor textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  min-height: 320px;
  max-height: 75vh;
  resize: vertical;
  padding: 12px;
  border: 1px solid #a78bfa;
  border-radius: 8px;
  background: #141821;
  color: #e2e8f0;
  font: inherit;
  line-height: 1.6;
}
.message-edit-error { color: #fbbf24; }
.message:focus-within .msg-actions { opacity: 1; }

.user-text {
  white-space: pre-wrap;
  margin: 6px 0 0;
  font-size: 15px;
  line-height: 1.6;
  display: block;
}

.msg-actions {
  display: flex;
  flex-wrap: wrap;
  max-width: calc(100% - 28px);
  gap: 6px;
  position: absolute;
  top: 10px;
  right: 14px;
  opacity: 0;
  transition: opacity 0.15s;
}
.conversation-visibility[aria-checked='true'] {
  color: #c4b5fd;
  border-color: rgba(167, 139, 250, 0.4);
}
.msg-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: #242832;
  border: 1px solid rgba(255, 255, 255, 0.1);
  color: #64748b;
  border-radius: 8px;
  padding: 4px 10px;
  font-size: 11px;
  cursor: pointer;
  font-family: inherit;
  transition:
    background 0.15s,
    color 0.15s,
    border-color 0.15s;
}
@media (hover: none) {
  .msg-actions {
    opacity: 1;
    position: static;
    margin-bottom: 5px;
  }
}
@media (hover: hover) {
  .message:hover .msg-actions {
    opacity: 1;
  }
  .msg-action-btn:hover {
    background: rgba(167, 139, 250, 0.12);
    border-color: rgba(167, 139, 250, 0.3);
    color: #c4b5fd;
  }
}
.msg-action-btn:active {
  background: rgba(167, 139, 250, 0.12);
  border-color: rgba(167, 139, 250, 0.3);
  color: #c4b5fd;
}

/* Inline source citation buttons (rendered by renderMarkdown). */
:deep(.inline-source-btn) {
  display: inline-flex;
  align-items: center;
  user-select: none;
  gap: 1px;
  background: #7c3aed33;
  color: #c4b5fd;
  border: 1px solid #7c3aed55;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  padding: 0 5px;
  margin: 0 1px;
  cursor: pointer;
  vertical-align: super;
  line-height: 1.4;
  font-family: inherit;
}
:deep(.inline-source-icon) {
  font-size: 9px;
}

/* Image citations row. */
.citation-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0 4px;
}
.citation-image-thumb {
  cursor: pointer;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid #334155;
  max-width: 140px;
}
.citation-image-thumb img {
  display: block;
  width: 140px;
  height: 100px;
  object-fit: cover;
}
.citation-image-label {
  display: block;
  padding: 4px 6px;
  font-size: 11px;
  color: #94a3b8;
  background: #1e293b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Welcome 2-column layout. */
.welcome-two-col {
  display: flex;
  gap: 20px;
  min-height: 160px;
}
.welcome-left-col {
  flex: 1;
  min-width: 0;
}
.welcome-right-col {
  flex-shrink: 0;
  width: 240px;
  display: flex;
  align-items: flex-start;
}
@media (max-width: 1024px) {
  .welcome-two-col {
    flex-direction: column;
  }
  .welcome-right-col {
    width: 100%;
  }
}

/* Translation fade (text only, leaves images stable). */
.message-content-wrap :deep(.markdown-content) > *:not(:has(img)),
.user-text {
  transition:
    opacity 150ms ease,
    filter 150ms ease;
}
.message-content-wrap.is-translating :deep(.markdown-content) > *:not(:has(img)),
.user-text.is-translating {
  opacity: 0;
  filter: blur(2px);
}

/* Upload row inside first message. */
.welcome-upload-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 14px 0 2px;
}
.upload-file-name {
  font-size: 12px;
  color: #cbd5e1;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upload-file-status {
  font-size: 12px;
  color: #a78bfa;
}
.upload-error {
  font-size: 12px;
  color: #fbbf24;
}

/* Thread reply indicator. */
.thread-indicator {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  padding: 4px 10px;
  border-radius: 8px;
  background: rgba(167, 139, 250, 0.08);
  border: 1px solid rgba(167, 139, 250, 0.15);
  cursor: pointer;
  color: #a78bfa;
  font-size: 12px;
  font-weight: 500;
  transition:
    background 0.15s,
    border-color 0.15s;
}
.thread-indicator:hover {
  background: rgba(167, 139, 250, 0.15);
  border-color: rgba(167, 139, 250, 0.3);
}
.thread-count {
  color: #a78bfa;
}

/* Welcome message title (first H2) — larger and more prominent. */
.welcome-message :deep(.markdown-content h2:first-child) {
  font-size: 20px;
  font-weight: 700;
  margin: 0 0 10px;
  color: #f1f5f9;
  line-height: 1.3;
}

.welcome-message :deep(.markdown-content) {
  margin: 0;
}

/* Image generating label. */
.image-generating-label {
  margin: 6px 0 8px;
  font-size: 13px;
  color: #c4b5fd;
}

.image-prompt-detail {
  display: none;
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.4;
  color: rgba(255, 255, 255, 0.72);
  white-space: pre-wrap;
}

.image-morph-clickable {
  cursor: pointer;
}

/* Fade-in for the first partial frame. Paired with the v-if above so the
   wrap mounts at opacity 0 and eases to 1, giving the morph a smooth
   "reveal" instead of popping in at full brightness. */
.generated-image-fade-enter-active,
.generated-image-fade-leave-active {
  transition: opacity 320ms ease-in-out;
}

.generated-image-fade-enter-from,
.generated-image-fade-leave-to {
  opacity: 0;
}

.generated-image-fade-enter-to,
.generated-image-fade-leave-from {
  opacity: 1;
}

.image-swap-wrap {
  margin: 6px 0 8px;
}

.image-swap-shell {
  position: relative;
  width: min(70vh, 420px);
  max-width: 100%;
  aspect-ratio: 1 / 1;
  border-radius: 12px;
  overflow: hidden;
  background: rgba(167, 139, 250, 0.08);
}

.image-swap-image {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

/* Highlight.js code block sizing. */
:deep(pre) {
  border-radius: 8px;
  overflow-x: auto;
}
:deep(pre code.hljs) {
  padding: 14px 16px;
  font-size: 13px;
  line-height: 1.5;
  border-radius: 8px;
}

/* Hidden language detection tag — emitted by the model as structured metadata.
   Invisible to users but preserved in DOM for source-language detection. */
:deep(.lang-detect-hidden) {
  display: none;
}

/* Poem block. */
:deep(.poem-block) {
  text-align: center;
  margin: 20px 0;
  padding: 24px 28px 20px;
  background: rgba(167, 139, 250, 0.04);
  border-radius: 12px;
  border: 1px solid rgba(167, 139, 250, 0.1);
  overflow: hidden;
}
:deep(.poem-quote-mark) {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 48px;
  line-height: 1;
  color: rgba(167, 139, 250, 0.35);
  user-select: none;
}
:deep(.poem-body) {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 15.5px;
  line-height: 1.9;
  color: #d1d5db;
  font-style: italic;
  padding: 0 8px;
  letter-spacing: 0.01em;
  overflow-wrap: break-word;
  word-break: break-word;
}

/* Quote block — same layout as poem, amber/gold accent to differentiate. */
:deep(.quote-block) {
  text-align: center;
  margin: 20px 0;
  padding: 24px 28px 20px;
  background: rgba(251, 191, 36, 0.05);
  border-radius: 12px;
  border: 1px solid rgba(251, 191, 36, 0.15);
  overflow: hidden;
}
:deep(.quote-mark) {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 48px;
  line-height: 1;
  color: rgba(251, 191, 36, 0.4);
  user-select: none;
}
:deep(.quote-body) {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 15.5px;
  line-height: 1.9;
  color: #e5e0d0;
  font-style: italic;
  padding: 0 8px;
  letter-spacing: 0.01em;
  overflow-wrap: break-word;
  word-break: break-word;
}

/* Colored text markers. */
:deep(.text-color-green) {
  color: #86efac;
}
:deep(.text-color-red) {
  color: #ff6d6d;
}
:deep(.text-color-yellow) {
  color: #fde047;
}
:deep(.text-color-blue) {
  color: #93c5fd;
}
:deep(.text-color-purple) {
  color: #c4b5fd;
}
:deep(.text-color-orange) {
  color: #e69642;
}
:deep(.text-color-gold) {
  color: #ffda87;
}
:deep(.text-color-pink) {
  color: #f9a8d4;
}
:deep(.text-color-gray) {
  color: #94a3b8;
}

/* Ingredient measurement unit badges (volume = blue, weight = orange). */
:deep(li .munit) {
  display: inline-block;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 0.76em;
  font-weight: 700;
  vertical-align: baseline;
  letter-spacing: 0.03em;
  line-height: 1.6;
  user-select: text;
}
:deep(li .munit-vol) {
  background: rgba(147, 197, 253, 0.15);
  color: #93c5fd;
  border: 1px solid rgba(147, 197, 253, 0.3);
}
:deep(li .munit-wt) {
  background: rgba(253, 186, 116, 0.15);
  color: #fdba74;
  border: 1px solid rgba(253, 186, 116, 0.3);
}

/* File preview navigation arrows – rendered via Teleport above the modal. */
.file-nav-arrow {
  position: fixed;
  top: 50%;
  transform: translateY(-50%);
  z-index: 10000;
  width: 48px;
  height: 48px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.5);
  color: #fff;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
}

@media (hover: hover) {
  .file-nav-arrow:hover {
    background: rgba(0, 0, 0, 0.75);
  }
}

.file-nav-arrow:active {
  background: rgba(0, 0, 0, 0.75);
}

.file-nav-arrow--left {
  left: 16px;
}

.file-nav-arrow--right {
  right: 16px;
}
</style>
