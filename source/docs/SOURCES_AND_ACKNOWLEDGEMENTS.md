# 数据、方法与软件来源

项目代码为课程工程实现。第三方包的版权、许可和原论文归各自作者。完整已安装版本见根目录 requirements-lock.txt 与前端 package-lock.json；未替第三方软件重新声明许可。

## 数据

- Yeh, I.-C.，Default of Credit Card Clients，UCI，30,000条，https://doi.org/10.24432/C55S3H 。通过UCI官方ZIP下载，保留原始文件SHA-256与处理清单，CC BY 4.0。
- Moro, S.、Rita, P.、Cortez, P.，Bank Marketing，UCI，https://doi.org/10.24432/C5K306 。使用bank-additional-full.csv，41,188条，按原始行顺序留出，CC BY 4.0。

## 方法与实现

- LIME：Ribeiro, Singh, Guestrin，KDD 2016，https://doi.org/10.1145/2939672.2939778 ；调用lime库，并额外独立评价局部近似误差。
- SHAP：Lundberg, Lee，NeurIPS 2017，https://arxiv.org/abs/1705.07874 ；调用shap的PermutationExplainer解释实际校准管道，树输出另行标注。
- EBM：调用InterpretML的ExplainableBoostingClassifier，https://github.com/interpretml/interpret 。
- XGBoost：Chen, Guestrin，KDD 2016，https://doi.org/10.1145/2939672.2939785 。
- TabNet：Arik, Pfister，AAAI 2021，https://arxiv.org/abs/1908.07442 ；使用pytorch-tabnet并读取真实掩码。
- FT-Transformer：Gorishniy et al.，NeurIPS 2021，https://arxiv.org/abs/2106.11959 ；工程实现为单独标注的复现变体。
- DiCE：Mothilal, Sharma, Tan，FAT* 2020，https://doi.org/10.1145/3351095.3372850 ；random / genetic基线使用dice-ml，补充原始模型阈值映射与约束审计。

## 工具与致谢

后端采用FastAPI、SQLAlchemy、scikit-learn、PyTorch、MLflow等；前端采用React、Ant Design、ECharts、TanStack Query、Lucide等；验证采用pytest、Ruff、Playwright与axe-core；科研图表采用Matplotlib。框架与算法的使用不作为本项目原创算法贡献。

科研图表实现参考了本地 scientific-visualization 技能中的可追溯、缺失值与导出审核工作规范。依其引用要求致谢：Timothy Kassis, Vinayak Agarwal, Yuhuan He, Darshil Patel, Aubrey M. Brueckner，*Scientific Agent Skills: A Library of Procedural Knowledge for Research Agents*，2026，https://doi.org/10.48550/arXiv.2609.00065 。这是工具工作流来源，不是本项目实验性能的证据。
