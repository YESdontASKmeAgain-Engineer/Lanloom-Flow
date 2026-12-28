package com.lanloom.flow;

import android.content.Context;
import android.text.InputType;
import android.util.AttributeSet;
import android.view.KeyEvent;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputConnectionWrapper;
import android.widget.EditText;

/**
 * Invisible helper editor that turns soft-keyboard input (including Chinese IME
 * composition results) into host events:
 *  - commitText(text)      -> typed text on the PC
 *  - deleteSurroundingText -> Backspace key
 *  - sendKeyEvent          -> Enter / Backspace / arrows
 * Nothing is stored in the editor itself, so it never accumulates text.
 */
public class ImeEditText extends EditText {

    public interface Sink {
        void onCommitText(String text);

        void onDeleteBackward();

        void onImeKey(int keyCode);
    }

    private Sink sink;

    public ImeEditText(Context context) {
        super(context);
    }

    public ImeEditText(Context context, AttributeSet attrs) {
        super(context, attrs);
    }

    public ImeEditText(Context context, AttributeSet attrs, int defStyleAttr) {
        super(context, attrs, defStyleAttr);
    }

    public void setSink(Sink sink) {
        this.sink = sink;
    }

    @Override
    public InputConnection onCreateInputConnection(EditorInfo outAttrs) {
        InputConnection base = super.onCreateInputConnection(outAttrs);
        if (base == null) {
            return null;
        }
        if (outAttrs != null) {
            outAttrs.inputType = InputType.TYPE_CLASS_TEXT
                    | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                    | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS;
            outAttrs.imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI
                    | EditorInfo.IME_FLAG_NO_FULLSCREEN
                    | EditorInfo.IME_ACTION_NONE;
        }
        return new InputConnectionWrapper(base, true) {
            @Override
            public boolean commitText(CharSequence text, int newCursorPosition) {
                Sink target = sink;
                if (target != null && text != null) {
                    target.onCommitText(text.toString());
                }
                return true;
            }

            @Override
            public boolean setComposingText(CharSequence text, int newCursorPosition) {
                // Composing previews (e.g. pinyin candidates) stay on the tablet;
                // only the committed result is sent to the PC.
                return true;
            }

            @Override
            public boolean finishComposingText() {
                return true;
            }

            @Override
            public boolean deleteSurroundingText(int beforeLength, int afterLength) {
                Sink target = sink;
                if (target != null && beforeLength > 0) {
                    for (int i = 0; i < beforeLength; i++) {
                        target.onDeleteBackward();
                    }
                }
                return true;
            }

            @Override
            public boolean deleteSurroundingTextInCodePoints(int beforeLength, int afterLength) {
                Sink target = sink;
                if (target != null && beforeLength > 0) {
                    for (int i = 0; i < beforeLength; i++) {
                        target.onDeleteBackward();
                    }
                }
                return true;
            }

            @Override
            public boolean sendKeyEvent(KeyEvent event) {
                Sink target = sink;
                if (target != null && event != null) {
                    if (event.getAction() == KeyEvent.ACTION_DOWN) {
                        target.onImeKey(event.getKeyCode());
                    }
                    return true;
                }
                return super.sendKeyEvent(event);
            }
        };
    }
}
