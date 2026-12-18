import OpenAI from 'openai';
import { config } from '../config';
import { logger } from '../utils/logger';
import type { IAIService } from '../types';

/**
 * AI 服务 — 封装 OpenAI 兼容 API 调用
 * 支持文本生成、摘要生成
 * 当 API Key 无效时降级为模拟内容
 */
export class AIService implements IAIService {
  private client: OpenAI | null = null;
  private hasValidKey: boolean = false;

  constructor() {
    if (config.ai.apiKey && config.ai.apiKey !== 'sk-placeholder' && config.ai.apiKey !== 'sk-your-ai-api-key-here') {
      this.client = new OpenAI({
        apiKey: config.ai.apiKey,
        baseURL: config.ai.baseUrl,
      });
      this.hasValidKey = true;
      logger.info('AI service initialized with API key');
    } else {
      logger.warn('AI_API_KEY not configured — AI actions will return mock content');
    }
  }

  /**
   * 文本生成
   * @param prompt 生成提示词
   * @param options.style 风格 (如 "活泼", "专业", "种草风")
   * @param options.length 长度 (如 "短", "中", "长")
   */
  async generateText(
    prompt: string,
    options?: { style?: string; length?: string }
  ): Promise<string> {
    if (!this.hasValidKey || !this.client) {
      return this.mockGenerate(prompt, options);
    }

    try {
      const styleHint = options?.style ? `风格要求: ${options.style}。` : '';
      const lengthHint = options?.length ? `长度要求: ${options.length}。` : '';

      const response = await this.client.chat.completions.create({
        model: config.ai.model,
        messages: [
          {
            role: 'system',
            content: '你是一个专业的内容创作助手，擅长生成电商文案、社交媒体内容、产品描述等。',
          },
          {
            role: 'user',
            content: `${styleHint}${lengthHint}\n\n请根据以下需求生成内容:\n${prompt}`,
          },
        ],
        max_tokens: 2000,
        temperature: 0.7,
      });

      const content = response.choices[0]?.message?.content || '';
      logger.info('AI text generated', { prompt_length: prompt.length, result_length: content.length });
      return content;
    } catch (err: any) {
      logger.error('AI generateText failed, using mock', { error: err.message });
      return this.mockGenerate(prompt, options);
    }
  }

  /**
   * 摘要生成
   */
  async summarize(text: string, maxTokens: number = 500): Promise<string> {
    if (!this.hasValidKey || !this.client) {
      return `[模拟摘要] ${text.substring(0, 100)}...`;
    }

    try {
      const response = await this.client.chat.completions.create({
        model: config.ai.model,
        messages: [
          {
            role: 'system',
            content: '请将以下内容总结为简洁的中文摘要，突出关键数据和结论。',
          },
          {
            role: 'user',
            content: text,
          },
        ],
        max_tokens: maxTokens,
        temperature: 0.3,
      });

      return response.choices[0]?.message?.content || '';
    } catch (err: any) {
      logger.error('AI summarize failed, using mock', { error: err.message });
      return `[模拟摘要] ${text.substring(0, 100)}...`;
    }
  }

  /** 降级: 模拟生成内容 */
  private mockGenerate(prompt: string, options?: { style?: string; length?: string }): string {
    const style = options?.style || '通用';
    const now = new Date().toLocaleString('zh-CN');
    return `[模拟生成内容 | 风格: ${style} | 时间: ${now}]\n\n根据提示词生成的内容:\n${prompt.substring(0, 200)}\n\n(配置 AI_API_KEY 后将调用真实 AI API 生成内容)`;
  }
}

/** 单例 */
export const aiService = new AIService();
