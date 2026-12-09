using System;
using System.Collections.Generic;
using TMPro;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;
using LLMUnitySamples;

public class AlphaChatScrollFade : MonoBehaviour
{
    private const float ScrollThresholdPx = 4f;
    private const float TopFadeFrac = 0.14f;
    private const float BottomFadeFrac = 0.12f;

    private const string PropBottomStart = "_FadeBottomStart";
    private const string PropBottomEnd = "_FadeBottomEnd";
    private const string PropTopStart = "_FadeTopStart";
    private const string PropTopEnd = "_FadeTopEnd";

    private ChatBot chatBot;
    private ScrollRect scrollRect;
    private RectTransform contentRect;
    private RectTransform viewportRect;

    private Material[] mats;
    private float[] origTopStart;
    private float[] origTopEnd;
    private float[] origBottomStart;
    private float[] origBottomEnd;

    private readonly Vector3[] vpWorldCorners = new Vector3[4];
    private readonly Vector3[] bubbleWorldCorners = new Vector3[4];

    private bool listenerAttached;
    private bool hasAppliedState;
    private bool lastShowTopFade;
    private bool lastShowBottomFade;
    private float lastTopStart;
    private float lastTopEnd;
    private float lastBotStart;
    private float lastBotEnd;

    public static void Attach(ChatBot bot)
    {
        try
        {
            if (bot == null) return;
            AlphaChatScrollFade existing = bot.GetComponent<AlphaChatScrollFade>();
            if (existing != null)
            {
                existing.Bind(bot);
                return;
            }
            AlphaChatScrollFade ctrl = bot.gameObject.AddComponent<AlphaChatScrollFade>();
            ctrl.Bind(bot);
            Debug.Log("[AlphaChatScrollFade] Attached scroll-position-aware fade & clip controller to ChatBot.");
        }
        catch (Exception ex)
        {
            Debug.LogError("[AlphaChatScrollFade] Attach failed: " + ex);
        }
    }

    public void Bind(ChatBot bot)
    {
        chatBot = bot;
        CaptureMaterials();
        ResolveScrollRect();
        EvaluateAndApply(true);
    }

    private void CaptureMaterials()
    {
        if (chatBot == null) return;

        mats = new Material[4]
        {
            chatBot.aiMaterial,
            chatBot.playerMaterial,
            chatBot.aiTextMaterial,
            chatBot.playerTextMaterial
        };

        origTopStart = new float[4];
        origTopEnd = new float[4];
        origBottomStart = new float[4];
        origBottomEnd = new float[4];

        for (int i = 0; i < 4; i++)
        {
            Material m = mats[i];
            if (m == null) continue;

            if (m.HasProperty(PropTopStart) && m.HasProperty(PropTopEnd))
            {
                float ts = m.GetFloat(PropTopStart);
                float te = m.GetFloat(PropTopEnd);
                if (ts < te)
                {
                    origTopStart[i] = ts;
                    origTopEnd[i] = te;
                }
                else
                {
                    origTopStart[i] = i >= 2 ? 0.65f : 0.70f;
                    origTopEnd[i] = i >= 2 ? 0.70f : 0.75f;
                }
            }

            if (m.HasProperty(PropBottomStart) && m.HasProperty(PropBottomEnd))
            {
                float bs = m.GetFloat(PropBottomStart);
                float be = m.GetFloat(PropBottomEnd);
                if (bs < be)
                {
                    origBottomStart[i] = bs;
                    origBottomEnd[i] = be;
                }
                else
                {
                    origBottomStart[i] = 0.01f;
                    origBottomEnd[i] = 0.322f;
                }
            }
        }
    }

    private void ResolveScrollRect()
    {
        if (chatBot == null) return;

        ScrollRect sr = chatBot.scrollRect;
        if (sr == null)
        {
            sr = chatBot.GetComponentInParent<ScrollRect>();
        }
        if (sr == null && chatBot.chatContainer != null)
        {
            sr = chatBot.chatContainer.GetComponentInParent<ScrollRect>();
        }

        if (sr != null && sr != scrollRect)
        {
            if (scrollRect != null && listenerAttached)
            {
                scrollRect.onValueChanged.RemoveListener(new UnityAction<Vector2>(OnScrollChanged));
                listenerAttached = false;
            }
            scrollRect = sr;
        }

        if (scrollRect != null)
        {
            if (!listenerAttached)
            {
                scrollRect.onValueChanged.AddListener(new UnityAction<Vector2>(OnScrollChanged));
                listenerAttached = true;
            }

            contentRect = scrollRect.content;
            if (contentRect == null && chatBot.chatContainer != null)
            {
                contentRect = chatBot.chatContainer.GetComponent<RectTransform>();
            }

            viewportRect = scrollRect.viewport;
            if (viewportRect == null)
            {
                viewportRect = scrollRect.GetComponent<RectTransform>();
            }
        }
    }

    private void OnEnable()
    {
        EvaluateAndApply(true);
    }

    private void LateUpdate()
    {
        if (scrollRect == null || contentRect == null || viewportRect == null)
        {
            ResolveScrollRect();
        }
        EvaluateAndApply(false);
    }

    private void OnDestroy()
    {
        if (scrollRect != null && listenerAttached)
        {
            scrollRect.onValueChanged.RemoveListener(new UnityAction<Vector2>(OnScrollChanged));
            listenerAttached = false;
        }
        if (mats != null)
        {
            for (int i = 0; i < mats.Length; i++)
            {
                Material m = mats[i];
                if (m == null) continue;
                if (m.HasProperty(PropBottomStart)) m.SetFloat(PropBottomStart, origBottomStart[i]);
                if (m.HasProperty(PropBottomEnd)) m.SetFloat(PropBottomEnd, origBottomEnd[i]);
                if (m.HasProperty(PropTopStart)) m.SetFloat(PropTopStart, origTopStart[i]);
                if (m.HasProperty(PropTopEnd)) m.SetFloat(PropTopEnd, origTopEnd[i]);
            }
        }
    }

    private void OnScrollChanged(Vector2 pos)
    {
        EvaluateAndApply(false);
    }

    private void EvaluateAndApply(bool force)
    {
        bool showTopFade = false;
        bool showBottomFade = false;

        if (scrollRect != null && contentRect != null && viewportRect != null)
        {
            float contentH = contentRect.rect.height;
            float viewH = viewportRect.rect.height;
            float overflow = contentH - viewH;

            if (overflow > ScrollThresholdPx)
            {
                // ScrollRect.verticalNormalizedPosition: 0.0 = at bottom (newest), 1.0 = at top (oldest)
                float vNorm = Mathf.Clamp01(scrollRect.verticalNormalizedPosition);
                float distFromBottomPx = vNorm * overflow;
                float scrollTopPx = (1f - vNorm) * overflow;

                // Bottom fade only enabled when scrolled up (scrollTop + clientHeight < scrollHeight - threshold)
                showBottomFade = distFromBottomPx > ScrollThresholdPx;
                // Top fade only enabled when scrolled down from top (scrollTop > 0)
                showTopFade = scrollTopPx > ScrollThresholdPx;
            }
        }

        float vpTopFromTop01 = 0.06f;
        float vpBotFromTop01 = 0.755f;
        bool hasViewportBounds = false;

        if (viewportRect != null)
        {
            viewportRect.GetWorldCorners(vpWorldCorners);
            Canvas rootCanvas = viewportRect.GetComponentInParent<Canvas>();
            Camera uiCam = (rootCanvas != null && rootCanvas.renderMode != RenderMode.ScreenSpaceOverlay) ? rootCanvas.worldCamera : null;
            Vector2 spBot = RectTransformUtility.WorldToScreenPoint(uiCam, vpWorldCorners[0]);
            Vector2 spTop = RectTransformUtility.WorldToScreenPoint(uiCam, vpWorldCorners[2]);
            float sh = Mathf.Max(1f, (float)Screen.height);
            vpTopFromTop01 = Mathf.Clamp01(1f - (spTop.y / sh));
            vpBotFromTop01 = Mathf.Clamp01(1f - (spBot.y / sh));
            hasViewportBounds = vpWorldCorners[2].y > vpWorldCorners[0].y;
        }

        ApplyShaderFadeMasks(showTopFade, showBottomFade, vpTopFromTop01, vpBotFromTop01, force);

        if (hasViewportBounds)
        {
            ClipAndFadeBubbles(showTopFade, showBottomFade);
        }
    }

    private void ApplyShaderFadeMasks(bool showTopFade, bool showBottomFade, float vpTopFromTop01, float vpBotFromTop01, bool force)
    {
        float vpSpan01 = Mathf.Max(0.10f, vpBotFromTop01 - vpTopFromTop01);
        float topStart = showTopFade ? Mathf.Clamp01(vpTopFromTop01 + 0.005f) : 0f;
        float topEnd = showTopFade ? Mathf.Clamp01(vpTopFromTop01 + vpSpan01 * TopFadeFrac) : 0f;

        float botStart = showBottomFade ? Mathf.Clamp01(vpBotFromTop01 - vpSpan01 * BottomFadeFrac) : 1f;
        float botEnd = showBottomFade ? Mathf.Clamp01(vpBotFromTop01 - 0.005f) : 1f;

        if (!force && hasAppliedState &&
            showTopFade == lastShowTopFade &&
            showBottomFade == lastShowBottomFade &&
            Mathf.Abs(topStart - lastTopStart) < 0.002f &&
            Mathf.Abs(topEnd - lastTopEnd) < 0.002f &&
            Mathf.Abs(botStart - lastBotStart) < 0.002f &&
            Mathf.Abs(botEnd - lastBotEnd) < 0.002f)
        {
            return;
        }

        if (mats == null) return;

        for (int i = 0; i < mats.Length; i++)
        {
            Material m = mats[i];
            if (m == null) continue;

            // MateEngine's ScreenSpaceCamera + PostProcess D3D11 setup uses screenY 0 (top) -> 1 (bottom):
            // _FadeBottom* controls the TOP fade edge, _FadeTop* controls the BOTTOM fade edge.
            if (m.HasProperty(PropBottomStart) && m.HasProperty(PropBottomEnd))
            {
                m.SetFloat(PropBottomStart, topStart);
                m.SetFloat(PropBottomEnd, topEnd);
            }

            if (m.HasProperty(PropTopStart) && m.HasProperty(PropTopEnd))
            {
                m.SetFloat(PropTopStart, botStart);
                m.SetFloat(PropTopEnd, botEnd);
            }
        }

        lastShowTopFade = showTopFade;
        lastShowBottomFade = showBottomFade;
        lastTopStart = topStart;
        lastTopEnd = topEnd;
        lastBotStart = botStart;
        lastBotEnd = botEnd;
        hasAppliedState = true;
    }

    private void ClipAndFadeBubbles(bool showTopFade, bool showBottomFade)
    {
        if (contentRect == null) return;

        float vpMinY = vpWorldCorners[0].y;
        float vpMaxY = vpWorldCorners[2].y;
        float vpHeightWorld = vpMaxY - vpMinY;
        if (vpHeightWorld <= 0.001f) return;

        float topFadeWorld = vpHeightWorld * TopFadeFrac;
        float botFadeWorld = vpHeightWorld * BottomFadeFrac;

        int count = contentRect.childCount;
        for (int i = 0; i < count; i++)
        {
            RectTransform bubbleRt = contentRect.GetChild(i) as RectTransform;
            if (bubbleRt == null || !bubbleRt.gameObject.activeInHierarchy) continue;

            bubbleRt.GetWorldCorners(bubbleWorldCorners);
            float bMinY = bubbleWorldCorners[0].y;
            float bMaxY = bubbleWorldCorners[2].y;
            float bCenterY = 0.5f * (bMinY + bMaxY);

            bool completelyOutside = (bMaxY <= vpMinY + 0.0001f) || (bMinY >= vpMaxY - 0.0001f);

            float textAlpha = 1f;
            if (completelyOutside)
            {
                textAlpha = 0f;
            }
            else
            {
                if (showTopFade && topFadeWorld > 0.0001f)
                {
                    float distFromTop = vpMaxY - bCenterY;
                    textAlpha *= Mathf.Clamp01(distFromTop / topFadeWorld);
                }
                if (showBottomFade && botFadeWorld > 0.0001f)
                {
                    float distFromBot = bCenterY - vpMinY;
                    textAlpha *= Mathf.Clamp01(distFromBot / botFadeWorld);
                }
            }

            // OverrideSorting on bubble Canvases bypasses Viewport's RectMask2D;
            // apply Viewport's clip rect directly in each bubble Canvas's local space.
            TextMeshProUGUI tmp = bubbleRt.GetComponent<TextMeshProUGUI>();
            if (tmp != null)
            {
                Vector3 bl = bubbleRt.InverseTransformPoint(vpWorldCorners[0]);
                Vector3 tr = bubbleRt.InverseTransformPoint(vpWorldCorners[2]);
                Rect clipInBubble = Rect.MinMaxRect(
                    Mathf.Min(bl.x, tr.x),
                    Mathf.Min(bl.y, tr.y),
                    Mathf.Max(bl.x, tr.x),
                    Mathf.Max(bl.y, tr.y)
                );

                tmp.SetClipRect(clipInBubble, true);
                CanvasRenderer tcr = tmp.canvasRenderer;
                if (tcr != null)
                {
                    tcr.cull = completelyOutside || textAlpha <= 0.005f;
                }
                if (Mathf.Abs(tmp.alpha - textAlpha) > 0.01f)
                {
                    tmp.alpha = textAlpha;
                }

                TMP_SubMeshUI[] subs = bubbleRt.GetComponentsInChildren<TMP_SubMeshUI>(true);
                for (int s = 0; s < subs.Length; s++)
                {
                    TMP_SubMeshUI sub = subs[s];
                    if (sub == null) continue;
                    sub.SetClipRect(clipInBubble, true);
                    CanvasRenderer scr = sub.canvasRenderer;
                    if (scr != null)
                    {
                        scr.cull = completelyOutside || textAlpha <= 0.005f;
                    }
                    sub.CrossFadeAlpha(textAlpha, 0f, true);
                }
            }

            Image[] imgs = bubbleRt.GetComponentsInChildren<Image>(true);
            for (int j = 0; j < imgs.Length; j++)
            {
                Image img = imgs[j];
                if (img == null) continue;
                RectTransform imgRt = img.rectTransform;
                if (imgRt == null) continue;

                imgRt.GetWorldCorners(bubbleWorldCorners);
                bool imgOutside = (bubbleWorldCorners[2].y <= vpMinY + 0.0001f) || (bubbleWorldCorners[0].y >= vpMaxY - 0.0001f);

                Vector3 ibl = imgRt.InverseTransformPoint(vpWorldCorners[0]);
                Vector3 itr = imgRt.InverseTransformPoint(vpWorldCorners[2]);
                Rect clipInImage = Rect.MinMaxRect(
                    Mathf.Min(ibl.x, itr.x),
                    Mathf.Min(ibl.y, itr.y),
                    Mathf.Max(ibl.x, itr.x),
                    Mathf.Max(ibl.y, itr.y)
                );
                img.SetClipRect(clipInImage, true);
                CanvasRenderer icr = img.canvasRenderer;
                if (icr != null)
                {
                    icr.cull = imgOutside;
                }
            }
        }
    }
}
