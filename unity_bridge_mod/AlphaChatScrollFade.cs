using System;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;
using LLMUnitySamples;

public class AlphaChatScrollFade : MonoBehaviour
{
    private const float ScrollThresholdPx = 4f;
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

    private bool listenerAttached;
    private bool hasAppliedState;
    private bool lastShowTopFade;
    private bool lastShowBottomFade;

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
            Debug.Log("[AlphaChatScrollFade] Attached scroll-position-aware fade controller to ChatBot.");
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
                    // Fallback to MateEngine serialized defaults (text vs bubble)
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
        // Restore defaults on teardown
        ApplyFadeMasks(true, true, true);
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

        ApplyFadeMasks(showTopFade, showBottomFade, force);
    }

    private void ApplyFadeMasks(bool showTopFade, bool showBottomFade, bool force)
    {
        if (!force && hasAppliedState && showTopFade == lastShowTopFade && showBottomFade == lastShowBottomFade)
        {
            return;
        }

        if (mats == null) return;

        for (int i = 0; i < mats.Length; i++)
        {
            Material m = mats[i];
            if (m == null) continue;

            // NOTE: On MateEngine's ScreenSpaceCamera + PostProcessLayer D3D11 setup,
            // shader screenY runs 0 (top) -> 1 (bottom):
            //   - _FadeBottomStart/_FadeBottomEnd (0.01..0.322) controls the TOP fade
            //   - _FadeTopStart/_FadeTopEnd (0.65..0.75) controls the BOTTOM fade
            if (m.HasProperty(PropBottomStart) && m.HasProperty(PropBottomEnd))
            {
                if (showTopFade)
                {
                    m.SetFloat(PropBottomStart, origBottomStart[i]);
                    m.SetFloat(PropBottomEnd, origBottomEnd[i]);
                }
                else
                {
                    // Setting Start >= End disables fade in pixel shader (lt check fails -> 100% opaque)
                    m.SetFloat(PropBottomStart, 0f);
                    m.SetFloat(PropBottomEnd, 0f);
                }
            }

            if (m.HasProperty(PropTopStart) && m.HasProperty(PropTopEnd))
            {
                if (showBottomFade)
                {
                    m.SetFloat(PropTopStart, origTopStart[i]);
                    m.SetFloat(PropTopEnd, origTopEnd[i]);
                }
                else
                {
                    m.SetFloat(PropTopStart, 1f);
                    m.SetFloat(PropTopEnd, 1f);
                }
            }
        }

        lastShowTopFade = showTopFade;
        lastShowBottomFade = showBottomFade;
        hasAppliedState = true;
    }
}
