import os
import json
import datetime
import traceback
from pathlib import Path
from typing import Dict, List, Any

class LLMLogger:
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(LLMLogger, cls).__new__(cls)
            cls._instance.setup()
        return cls._instance
    
    def setup(self):
        self.log_dir = Path(__file__).parent / "logs"
        self.log_dir.mkdir(exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file = self.log_dir / f"llm_trace_{timestamp}.md"
        
        with open(self.log_file, "w") as f:
            f.write(f"# LLM Execution Trace\n")
            f.write(f"Started at: {datetime.datetime.now().isoformat()}\n\n")
            
    def log_call(self, model: str, messages: List[Dict], response: str, duration_ms: float = 0):
        with open(self.log_file, "a") as f:
            f.write(f"## Call: {model}\n")
            f.write(f"**Time**: {datetime.datetime.now().time()}\n\n")
            
            f.write("### 📥 Input Messages\n")
            for msg in messages:
                role = msg.get("role", "unknown")
                content = msg.get("content", "")
                f.write(f"**{role.upper()}**:\n")
                if isinstance(content, str):
                    f.write(f"```\n{content}\n```\n")
                else:
                    f.write(f"```json\n{json.dumps(content, indent=2)}\n```\n")
            
            f.write("### 📤 Output Response\n")
            try:
                # Try to pretty print JSON if response is JSON
                json_resp = json.loads(response)
                f.write(f"```json\n{json.dumps(json_resp, indent=2)}\n```\n")
            except:
                f.write(f"```\n{response}\n```\n")
            
            f.write("---\n\n")

    def log_step(self, step_name: str, details: str = ""):
        with open(self.log_file, "a") as f:
             f.write(f"## 🚀 STEP: {step_name}\n")
             if details:
                 f.write(f"{details}\n\n")
             f.write("---\n\n")

    def log_error(self, error_msg: str):
         with open(self.log_file, "a") as f:
             f.write(f"## ❌ ERROR\n")
             f.write(f"```\n{error_msg}\n```\n\n")

